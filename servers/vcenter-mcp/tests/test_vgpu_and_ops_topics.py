"""vGPU rows from the SDK device list, and the questions handed to VCF Operations.

2026-10-08, Playground: "GPU 호스트별 VGPU 프로파일 할당 현황" came back as
the host list; "패스워드 만료가 임박한 서비스 계정" as a per-object prompt;
"가장 시급한 개선 항목" / "이번 주 이슈와 조치 현황" were refused by the
model itself, once in English. The first is answered here now; the others
are refused by the server, in Korean, naming VCF Operations.
"""
import asyncio
import os
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun                                              # noqa: E402
from test_kb_external import _service as external_service, build_tar  # noqa: E402
from vcenter_mcp import vim_client                              # noqa: E402
from vcenter_mcp.roadmap import unsupported_topic               # noqa: E402
from vcenter_mcp.tools import slim_result                       # noqa: E402


def ask(svc, q, **kw):
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **kw)))


class TestVgpuRows(unittest.TestCase):
    def test_profile_of_a_vgpu_device_and_of_a_passthrough_gpu(self):
        vgpu = types.SimpleNamespace(backing=types.SimpleNamespace(vgpu="grid_a100-20c"))
        self.assertEqual(vim_client._vgpu_profile(vgpu), "grid_a100-20c")
        disk = types.SimpleNamespace(backing=types.SimpleNamespace(fileName="a.vmdk"))
        self.assertEqual(vim_client._vgpu_profile(disk), "")
        PT = type("VirtualPCIPassthrough", (), {})
        pt = PT()
        pt.backing = types.SimpleNamespace(id="0000:3b:00.0")
        self.assertEqual(vim_client._vgpu_profile(pt), "DirectPath I/O")

    def test_rows_merge_equal_profiles_and_keep_empty_gpu_hosts(self):
        svc = demo_dryrun.build()
        out = ask(svc, "GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.")
        self.assertTrue(out.get("ok"), out)
        table = out["data"]["table"]
        self.assertIn("grid_a100-40c ×2", table)             # two equal vGPUs, one row
        self.assertEqual(table.count("ks-llmtest4win"), 1)
        self.assertIn("(할당 없음) | esx10.rainbow.lab", table)  # GPU host, no VM
        self.assertIn("VCF Operations 에서 호스트별 GPU 사용률 알려줘", out.get("next", []))

    def test_only_the_assigned_profiles_are_shown_not_every_profile_the_host_offers(self):
        # 2026-10-14: each row carried the host's 30 supported L40S profiles.
        svc = demo_dryrun.build()
        table = ask(svc, "GPU 호스트별 VGPU 프로파일 할당 현황을 보여줘.")["data"]["table"]
        self.assertNotIn("host_profiles", table)
        self.assertNotIn(" · ", table)

    def test_one_vm_and_a_vm_without_gpu(self):
        svc = demo_dryrun.build()
        out = ask(svc, "ks-llmtest4win 의 vGPU 프로파일은?", name="ks-llmtest4win")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["data"]["table"].count("ks-llmtest4win"), 1)
        self.assertIn("grid_a100-40c ×2", out["data"]["table"])
        out = ask(svc, "bvx-testvm01 에 GPU 있어?", name="bvx-testvm01")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("data"), [])
        self.assertIn("없습니다", out.get("headline", ""))

    def test_gpu_utilisation_still_goes_to_operations(self):
        svc = demo_dryrun.build()
        out = ask(svc, "호스트별 GPU 사용률 알려줘")
        self.assertEqual(out.get("error"), "not_available_yet")
        self.assertEqual(out.get("owned_by"), "VCF Operations")

    def test_summary_counts_merged_rows(self):
        rows = [{"host": "h1", "vgpu_profile": "p ×2"}, {"host": "h1", "vgpu_profile": "q"},
                {"host": "h2", "vgpu_profile": ""}]
        s = vim_client._vgpu_summary(rows)
        self.assertEqual(s["assignments"], 3)
        self.assertEqual(s["per_host"], {"h1": {"p": 2, "q": 1}, "h2": {}})


class TestOperationsTopics(unittest.TestCase):
    def test_password_expiry_and_assessment_are_refused_naming_operations(self):
        svc = demo_dryrun.build()
        for q in ("패스워드 만료가 임박한 서비스 계정이 있어?",
                  "비밀번호 만료 예정인 계정 알려줘",
                  "지금 우리 VCF 환경에서 가장 시급한 개선 항목 3가지는?",
                  "이번 주 인프라 전체 이슈와 조치 현황을 요약해줘."):
            out = ask(svc, q)
            self.assertEqual(out.get("error"), "not_available_yet", q)
            self.assertEqual(out.get("owned_by"), "VCF Operations", q)
            # The ops server sits on the same agent: a redirect to ops_query,
            # with the sentence kept as a fallback only (2026-10-16).
            self.assertEqual(out.get("redirect"), "other_tool", q)
            self.assertEqual(out.get("other_tool"), "ops_query", q)
            self.assertNotIn("suggested_reply", out, q)
            self.assertIn("VCF Operations", out.get("fallback_reply", ""), q)
            self.assertNotIn("다음 버전", out.get("fallback_reply", ""), q)
            self.assertEqual(svc.vim.collected if hasattr(svc.vim, "collected") else [], [])

    def test_nsx_topology_is_the_nsx_servers_chart_not_networks(self):
        # "토폴로지" is a Networks word, but a sentence that names NSX is
        # nsx_query's picture (BACKLOG #103, 2026-10-20).
        self.assertEqual(unsupported_topic("NSX 네트워크 토폴로지 그려줘").key, "nsx_only")
        self.assertEqual(unsupported_topic("NSX 토폴로지 보여줘").key, "nsx_only")
        self.assertEqual(unsupported_topic("VM 간 통신 경로 토폴로지 보여줘").key, "netflow")

    def test_certificate_expiry_and_known_issues_are_not_caught(self):
        # "만료" alone must not catch certificates; "이슈" alone must not
        # catch the release notes.
        self.assertIsNone(unsupported_topic("인증서 만료가 임박한 호스트 있어?"))
        self.assertIsNone(unsupported_topic("VCF 9.1 에서 알려진 이슈가 뭐가 있어?"))
        self.assertIsNone(unsupported_topic("인증서 교체는 어떻게 해?"))

    def test_a_procedure_question_on_passwords_goes_to_the_knowledge_base(self):
        d = tempfile.mkdtemp()
        try:
            build_tar(d)
            svc = external_service("external", d)
            for q in ("SDDC Manager 비밀번호 순환은 어떻게 해?",
                      "root 계정 암호 변경 절차 알려줘",
                      "vGPU 프로파일 설정 방법"):
                out = ask(svc, q)
                self.assertEqual(out.get("redirect"), "knowledge_base", q)
            # Not a documentation question: still refused.
            out = ask(svc, "패스워드 만료가 임박한 서비스 계정이 있어?")
            self.assertEqual(out.get("error"), "not_available_yet")
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
