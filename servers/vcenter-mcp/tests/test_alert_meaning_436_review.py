"""Admin QA of #436 (PR #436, admin): three things the first fix got wrong.

  1. "vAPI Endpoint 서비스 상태 알람 무슨 의미야" / "vAPI Endpoint 상태 알람 의미가 뭐야" (no English service word) still
     opened the web-services manual: with the alarm words taken off, v / api / endpoint are the whole query and that
     manual says them on dozens of pages, so KB 345403 (title: "vapi-endpoint service ...") was not even a candidate.
     The article whose title names every word of the service -- also when the title runs them together ("vapi") -- is
     now a candidate and wins.
  2. A bare "<alert name> 알림이 무슨 뜻이야" ("NTP Servers are not reachable", "분산 스위치 설정 오류", "클러스터 용량
     경고", "Ops 에 뜬 경고", "이 알림", "HA 상태 경고") is Operations' alert definition; the first fix sent every one of
     them to the documents. The ask is a document question only when it names a vCenter service.
  3. The three sentences the PR body promised to the documents ("Immediate", "critical", "IPMI") stay with Operations
     for the same reason.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_alert_meaning_436_review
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

from vcenter_mcp.kb import KnowledgeBase, alert_symptom, wants_kb   # noqa: E402


class TestAnAlertNameIsNotAService(unittest.TestCase):

    def test_operations_alert_names_stay_with_operations(self):
        for q in ("NTP Servers are not reachable 알림은 무슨 뜻이야",
                  "분산 스위치 설정 오류 알림 무슨 의미야",
                  "클러스터 용량 경고 무슨 의미야",
                  "Ops 에 뜬 경고 무슨 뜻이야",
                  "이 알림 무슨 뜻이야?",
                  "HA 상태 경고 무슨 뜻이야",
                  "알람 무슨 뜻이야",
                  "Immediate 알림이 무슨 뜻이야",
                  "Host IPMI system event log status 알림이 무슨 뜻이야",
                  # The word "service" alone is not a vCenter service (admin re-QA of #436): Operations' own alerts.
                  "Ops 서비스 상태 알림 무슨 의미야", "Cloud Proxy 서비스 알림이 무슨 뜻이야",
                  "VCF Operations 수집기 서비스 중지 알림 무슨 뜻이야", "One or more services are not running 알림 무슨 뜻이야",
                  "Service is down 알림 무슨 뜻이야", "서비스 계정 잠김 알림 무슨 뜻이야",
                  "vSphere Kubernetes Service 알림 무슨 뜻이야", "NSX 서비스 상태 경보 무슨 뜻이야",
                  "Load Balancer 서비스 상태 알람 뜻이 뭐야"):
            with self.subTest(q=q):
                self.assertFalse(alert_symptom(q), q)

    def test_a_vcenter_service_is_a_document_question(self):
        for q in ("vAPI Endpoint 상태 알람 의미가 뭐야",
                  "vAPI Endpoint 서비스 상태 알람 무슨 의미야",
                  "vpxd 서비스 알람이 무슨 뜻이야",
                  "VMware vAPI Endpoint Service Health 알람 뜻이 뭐야"):
            with self.subTest(q=q):
                self.assertTrue(alert_symptom(q), q)
                self.assertTrue(wants_kb(q), q)


class TestTheServiceArticleIsACandidateWhenTheManualCrowdsThePool(unittest.TestCase):

    def test_korean_only_variants_open_the_service_article(self):
        directory = tempfile.mkdtemp()
        try:
            manual = []
            for n in range(260):   # the web-services manual: every page says v, api and endpoint
                manual.append("<h2>Page %d</h2><p>%s</p>" % (n, " ".join(
                    "The vAPI endpoint of the vSphere API accepts the request at this endpoint %d." % n
                    for _ in range(12))))
            filler = ["<h2>Topic %d</h2><p>%s</p>" % (n, " ".join(
                "Configure the datastore cluster and the storage policy for capacity group %d." % n
                for _ in range(6))) for n in range(500)]
            guide = ("<html><head><title>The vSphere Web Services API</title></head><body><h1>Web Services</h1>"
                     + "".join(manual + filler) + "</body></html>").encode()
            vapi = ("<html><head><title>vcenter - vapi-endpoint service won't start after an SSO admin exception"
                    "</title></head><body><h1>Issue</h1><h2>Resolution</h2><p>"
                    + " ".join("Restart the vapi-endpoint service after the SSO admin exception." for _ in range(1))
                    + "</p></body></html>").encode()
            with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
                for name, blob in (("web-services.html", guide), ("kb-345403.html", vapi)):
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    archive.addfile(info, io.BytesIO(blob))
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            for q in ("vAPI Endpoint 상태 알람 의미가 뭐야", "vAPI Endpoint 서비스 상태 알람 무슨 의미야"):
                with self.subTest(q=q):
                    out = kb.answer(q, max_chars=2400, lean=True)
                    self.assertTrue(str(out.get("headline", "")).startswith("KB 345403"), out.get("headline"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
