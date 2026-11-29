"""hostd and vpxa are the ESXi management agents (157, 2026-10-26).

"호스트의 hostd 서비스 상태를 확인하는 방법" opened "Check the Realized State of an
IPSec VPN Session" on "상태 확인" alone, and "hostd 재시작 방법" opened "Start a
Workload Domain": neither page says hostd.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_agents
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, expand_kb_terms, products_in  # noqa: E402

PAGES = {
    "vcf91-check-the-realized-state-of-an-ipsec-vpn-session.md": (
        "# Check the Realized State of an IPSec VPN Session\n\n"
        "## Check the Realized State of an IPSec VPN Session (p.3391)\n\n"
        "Check and verify the state and status of the session. The state realization is unknown "
        "at transport nodes. View the realized state with the get service status call; the "
        "service state and status show whether the session is up.\n"),
    "vcf91-starting-up-vmware-cloud-foundation.md": (
        "# Starting Up VMware Cloud Foundation\n\n## Start a Workload Domain (p.4256)\n\n"
        "You start the management components for a workload domain in a specific order. Start "
        "the hosts, then restart the clusters. Starting, restart and startup order of the "
        "workload domain components.\n"),
    "vcf91-restarting-management-agents-in-esxi.md": (
        "# Restarting Management Agents in ESXi\n\n## Restart management agents in ESXi (p.9001)\n\n"
        "In the ESXi Host Client select Host > Manage > Services and select the service (vpxa or "
        "hostd) to restart. From the ESXi Shell run /etc/init.d/hostd restart and "
        "/etc/init.d/vpxa restart.\n"),
    "vcf91-monitor-your-environment-with-vcf-health.md": (
        "# Monitor Your Environment with VCF Health\n\n"
        "## ESX Health in VCF Operations Health and Diagnostics (p.5330)\n\n"
        "ESX-related checks return an operational status, such as Critical for the hostd "
        "service, which indicates that the hostd process is down on the given host.\n\n"
        "## VCF Management Services Health in VCF Operations Health and Diagnostics (p.5341)\n\n"
        "The management services dashboard provides health metrics for services and service "
        "runtime nodes. Check the service status and the state of each service; view the "
        "services health, status and state of every management service.\n"),
}


class TestManagementAgents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(cls.dir, "addon-agents.tar"), "w") as archive:
            for name, body in PAGES.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.dir, min_score=0.1).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def top(self, request):
        hits = self.kb.search(request, limit=3)
        self.assertTrue(hits, request)
        return hits[0][0].kb_id

    def test_the_words(self):
        self.assertEqual(products_in("호스트의 hostd 서비스 상태"), ["hostd"])
        self.assertIn("agents", expand_kb_terms("vpxa 재시작 방법"))

    def test_an_agent_question_opens_a_page_that_names_the_agent(self):
        for q in ("호스트의 hostd 서비스 상태를 확인하는 방법", "hostd 서비스 상태 확인 방법",
                  "hostd 재시작 방법", "vpxa 재시작 방법"):
            self.assertEqual(self.top(q), "vcf91-restarting-management-agents-in-esxi", q)

    def test_without_the_agent_the_state_page_still_answers(self):
        self.assertEqual(self.top("IPSec VPN 세션 상태 확인 방법"),
                         "vcf91-check-the-realized-state-of-an-ipsec-vpn-session")


class TestTheSectionShownNamesTheAgent(unittest.TestCase):
    """157, 2026-10-26: "hostd 서비스 상태를 확인하는 방법" ranked the health manual on its
    ESX page (Critical for the hostd service) and opened its sibling "VCF Management
    Services Health", which never says hostd, on "service", "status" and "health"."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(cls.dir, "addon-health.tar"), "w") as archive:
            for name in ("vcf91-monitor-your-environment-with-vcf-health.md",
                         "vcf91-check-the-realized-state-of-an-ipsec-vpn-session.md"):
                data = PAGES[name].encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.dir, min_score=0.1).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_the_esx_health_page_not_its_sibling(self):
        for q in ("hostd 서비스 상태를 확인하는 방법", "hostd 서비스 상태 확인 방법"):
            out = self.kb.answer(q, limit=1, max_chars=2400)
            self.assertTrue(out.get("data"), q)
            self.assertTrue(out["data"][0]["section"].startswith("ESX Health"), (q, out["data"][0]))
