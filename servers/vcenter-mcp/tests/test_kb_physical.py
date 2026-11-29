"""The physical-layer manuals: Lenovo SR650 V4, NVIDIA vGPU 19, Arista 7050.

2026-10-16. Three add-on manuals joined the knowledge base for the lab's
hardware. The rules they needed: a product word in the sentence makes the
manual THE source (MANUAL_BOOST) and drops the product name from the
query; an event-id catalogue answers only code questions and the one
section headed by the code asked for wins; the NVIDIA guide's pages for
other hypervisors step back; and the Korean hardware vocabulary expands
to the English the manuals use, spaced or not.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import (KnowledgeBase, asks_document_inventory, expand_kb_terms,  # noqa: E402
                            is_log_dump, manual_in_context, phrases_in, wants_kb)

PAGES = {
    "sr650v4-power-supply-unit-replacement.md": (
        "# Power supply unit replacement\n\n## Power supply unit replacement (p.289)\n\n"
        "Follow the instructions in this section to remove and install a power supply unit.\n\n"
        "## Remove a power supply unit (p.289)\n\nAbout this task. Attention: read the installation "
        "guidelines. Disconnect the power cord from the power supply unit. Press the release tab and "
        "pull the power supply unit out of the bay. Procedure step 1 step 2 step 3.\n\n"
        "## Install a power supply unit (p.295)\n\nSlide the new power supply unit into the bay until "
        "it clicks. Connect the power cord. Make sure the power supply LED is lit green.\n"),
    "sr650v4-troubleshooting-by-symptom.md": (
        "# Troubleshooting by symptom\n\n## Memory problems (p.449)\n\nSee this section to resolve "
        "issues related to memory. Memory modules identified as failed. Complete the following "
        "procedure to solve the problem. Check the DIMM slots. Swap the failed memory module and "
        "restart the system to observe whether the error persists. If the error continues the "
        "module is defective and should be replaced.\n\n"
        "## Power on and power off problems (p.455)\n\nUse this information to resolve issues when "
        "powering on or powering off the server. The power button does not work (server does not "
        "start). Server does not power on. Make sure the power cords are connected and the LEDs on "
        "the power supply units work normally.\n"),
    "sr650v4-chapter-1-introduction.md": (
        "# Chapter 1. Introduction\n\n## Chapter 1. Introduction (p.11)\n\nThe ThinkSystem SR650 V4 "
        "server is a 2-socket 2U rack server featuring Intel Xeon 6 processors with memory and "
        "error-correcting features.\n"),
    "sr650v4msg-list-of-xclarity-controller-events.md": (
        "# List of XClarity Controller events\n\n"
        "## FQXSPEM4011I: XCC failed to log previous event [arg1]. (p.54)\n\n"
        "This message is for the use case where XCC failed to log a previous event. XCC event "
        "XCC event XCC event. Severity: Info. Memory error memory error.\n\n"
        "## FQXSPPW0002L: Power supply [PowerSupplyId] has Failed. (p.104)\n\n"
        "This message is for the use case when an implementation has detected that a power supply "
        "unit has failed. Severity: Error. User Action: reseat the power supply unit.\n"),
    "vgpu19-installing-the-virtual-gpu-manager-for-ubuntu.md": (
        "# Installing the NVIDIA Virtual GPU Manager for Ubuntu\n\n"
        "## Installing the NVIDIA Virtual GPU Manager for Ubuntu (p.52)\n\nInstall the NVIDIA "
        "Virtual GPU Manager package on the Ubuntu host. Procedure: install the deb package, "
        "reboot the host, verify the installation with nvidia-smi.\n"),
    "vgpu19-installing-the-virtual-gpu-manager-on-vmware-vsphere.md": (
        "# Installing the NVIDIA Virtual GPU Manager on VMware vSphere\n\n"
        "## Installing the NVIDIA Virtual GPU Manager on VMware vSphere (p.56)\n\nInstall the "
        "NVIDIA vGPU host driver VIB and the GPU management daemon on the ESXi host with esxcli "
        "software vib install, then reboot the host and verify with nvidia-smi.\n"),
    "vcf91-replacing-certificates.md": (
        "# Replacing Certificates\n\n## Replace Expired Certificates (p.3700)\n\nReplace the "
        "certificates with the certificate management procedure. Replace replacement replacing "
        "certificate certificates procedure steps order.\n"),
}


def build_tar(directory: str) -> None:
    with tarfile.open(os.path.join(directory, "addon-physical.tar"), "w") as archive:
        for name, body in PAGES.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestWords(unittest.TestCase):
    def test_hardware_terms_expand_spaced_or_packed(self):
        self.assertIn("supply", expand_kb_terms("전원 공급 장치 교체"))
        self.assertIn("supply", expand_kb_terms("전원공급장치 교체"))
        self.assertIn("memory", expand_kb_terms("메모리 오류"))
        self.assertIn("power", expand_kb_terms("서버가 부팅이 안 돼"))
        # A two-word expansion is also a title phrase.
        self.assertIn("power supply", phrases_in("전원공급장치 교체 절차"))
        self.assertIn("system fan", phrases_in("시스템팬 교체"))

    def test_product_words_put_the_manual_in_context(self):
        self.assertTrue(manual_in_context("sr650v4", "SR650 V4 에서 GPU 어댑터 교체 절차"))
        self.assertTrue(manual_in_context("sr650v4", "서버가 부팅이 안 될 때"))
        self.assertFalse(manual_in_context("sr650v4", "VCF 9.1 업그레이드 절차"))
        self.assertTrue(manual_in_context("arista7050", "상단 스위치 전원 케이블 연결 방법"))
        self.assertFalse(manual_in_context("vgpu19rn", "VCF 9.1 에서 알려진 이슈가 뭐가 있어?"))

    def test_event_ids_and_how_tos_are_document_questions(self):
        self.assertTrue(wants_kb("FQXSPPW0002L"))
        self.assertTrue(wants_kb("XCC 이벤트 FQXSPPW0002L 가 뭐야?"))
        self.assertTrue(wants_kb("ESXi 호스트에서 nvidia-smi 로 GPU 상태 확인하는 방법"))
        self.assertTrue(wants_kb("LED 가 주황색이면 무슨 뜻이야?"))
        self.assertTrue(wants_kb("7050SX2-72Q 전원 사양"))
        self.assertFalse(wants_kb("GPU 상태 보여줘"))

    def test_rightsizing_words_reach_the_capacity_pages(self):
        # "Right-sizing 권장 사항을 문서로" opened a transport-node page (159 demo, 2026-10-20).
        self.assertIn("rightsizing", expand_kb_terms("Right-sizing 권장 사항을 문서로 확인하고 싶어"))
        self.assertIn("recommendation", expand_kb_terms("Right-sizing 권장 사항을 문서로 확인하고 싶어"))
        self.assertIn("reclaim", expand_kb_terms("회수 가능한 자원"))
        self.assertIn("oversized", expand_kb_terms("과다 할당된 VM"))

    def test_a_question_about_the_documents_held_is_an_inventory_question(self):
        # Refused without a tool call on 159 (demo, 2026-10-20).
        for q in ("너가 가지고 있는 Broadcom KB 의 문서 리스트", "어떤 KB 문서를 가지고 있어?",
                  "가지고 있는 문서 목록 보여줘", "KB 문서 몇 개 있어?", "지식 베이스에 어떤 문서가 있어?"):
            self.assertTrue(asks_document_inventory(q), q)
        for q in ("KB 318352 보여줘", "VCF 9.1 문서 p.4762 요약해줘", "VM 목록 보여줘",
                  "인증서 교체 문서 보여줘", "vCenter 로그 파일 어디 있어?", "스냅샷 목록 보여줘"):
            self.assertFalse(asks_document_inventory(q), q)

    def test_where_a_log_file_lives_is_a_document_question(self):
        # 2026-10-19: the log-location note answers these, not Logs.
        self.assertTrue(wants_kb("ESXi 로그 파일 경로가 어디야?"))
        self.assertTrue(wants_kb("vpxd.log 는 어디에 있어?"))
        self.assertTrue(wants_kb("vmkernel.log 경로"))
        self.assertFalse(wants_kb("로그 봐줘"))
        self.assertFalse(wants_kb("VM 이 왜 꺼졌는지 로그 봐줘"))

    def test_a_table_of_log_files_is_not_a_log_dump(self):
        rows = "\n".join(f"| /var/log/{n}.log | {n} 로그 — 설명 {i} |" for i, n in enumerate(
            ["vmkernel", "hostd", "vpxa", "fdm", "vobd", "syslog", "vmkwarning", "shell", "esxupdate"]))
        self.assertFalse(is_log_dump("| 파일 | 내용 |\n|---|---|\n" + rows + "\n" * 3 + "x" * 200))
        catalogue = " ".join(f"{n}.log: The main log for {n} service and its events." for n in
                             ["vpxd", "vpxd-profiler", "wcpsvc", "cim-diag", "drmdump", "ls", "vimtool", "stats"])
        self.assertFalse(is_log_dump(catalogue))


class TestRanking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        build_tar(cls.dir)
        cls.kb = KnowledgeBase(source=cls.dir, min_score=0.1).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def top(self, request):
        hits = self.kb.search(request, limit=3)
        self.assertTrue(hits, request)
        return hits[0][0]

    def test_a_named_server_part_beats_the_certificate_page(self):
        self.assertEqual(self.top("전원 공급 장치 교체 절차").kb_id,
                         "sr650v4-power-supply-unit-replacement")
        self.assertEqual(self.top("SR650 V4 PSU 교체 방법").kb_id,
                         "sr650v4-power-supply-unit-replacement")

    def test_product_name_does_not_pull_the_intro_page(self):
        section = self.top("SR650 V4 메모리 오류가 나면 어떻게 해?")
        self.assertEqual(section.kb_id, "sr650v4-troubleshooting-by-symptom")
        self.assertTrue(section.heading.startswith("Memory problems"))

    def test_the_event_asked_for_wins_over_a_chattier_neighbour(self):
        section = self.top("XCC 이벤트 FQXSPPW0002L 가 뭐야?")
        self.assertTrue(section.heading.startswith("FQXSPPW0002L"), section.heading)

    def test_the_event_catalogue_stays_out_of_symptom_questions(self):
        self.assertEqual(self.top("서버 메모리 오류가 나면 어떻게 해?").kb_id,
                         "sr650v4-troubleshooting-by-symptom")

    def test_the_vsphere_page_of_the_vgpu_guide_unless_another_platform_is_named(self):
        self.assertIn("vsphere", self.top("vGPU 매니저 VIB 설치 절차").kb_id)
        self.assertIn("ubuntu", self.top("Ubuntu 에 vGPU 매니저 설치 절차").kb_id)

    def test_the_inventory_counts_documents_by_family(self):
        families = {label: (group, n, unit) for group, label, n, unit in self.kb.inventory()}
        self.assertEqual(families["Lenovo SR650 V4 사용 설명서"],
                         ("물리 장비 문서", sum(1 for n in PAGES if n.startswith("sr650v4-")), "절"))
        self.assertEqual(families["VCF 9.1 문서"], ("VCF 9.1 매뉴얼", sum(1 for n in PAGES if n.startswith("vcf91-")), "절"))
        out = self.kb.inventory_result(["인증서 교체 방법"])
        self.assertIn("이 서버가 가진 문서", out["headline"])
        self.assertIn("물리 장비 문서", out["headline"])
        self.assertIn("제목 전체를 나열하지는 않습니다", out["headline"])
        self.assertEqual(out["next"], ["인증서 교체 방법"])
        table = out["data"]["table"]
        self.assertTrue(table.startswith("| 구분 | 문서 | 수 |"), table)
        self.assertIn("| 물리 장비 문서 | Lenovo SR650 V4 사용 설명서 |", table)
        # The 구분 is written once per group: the second physical manual's row starts blank.
        self.assertIn("|  | NVIDIA vGPU 19 문서 |", table)

    def test_how_many_documents_is_not_a_follow_up(self):
        # "KB 문서 몇 개야?" alone fell into no_previous_question (QA #14 M3):
        # the subjectless-follow-up gate read "KB 문서" as the remedy ask.
        import asyncio
        sys.path.insert(0, os.path.dirname(__file__))
        import demo_dryrun
        from vcenter_mcp.tools import slim_result
        svc = demo_dryrun.build(cap=2800)
        svc.kb = self.kb
        for q in ("KB 문서 몇 개야?", "KB 몇 개 있어?"):
            out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
            self.assertIn("이 서버가 가진 문서", out.get("headline", ""), (q, out))
        # ...and it is not a question "해결 방법 알려줘" can continue from
        # (QA 2 on #14: KB 323107 came back for the inventory answer).
        svc.turns.forget() if hasattr(svc.turns, "forget") else None
        svc._last_question = ("", 0.0)
        asyncio.run(svc.query(request="KB 문서 몇 개야?", limit=15))
        out = slim_result(asyncio.run(svc.query(request="해결 방법 알려줘", limit=15)))
        self.assertEqual(out.get("error"), "no_previous_question", out)


if __name__ == "__main__":
    unittest.main()
