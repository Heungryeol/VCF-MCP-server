"""#1170 Q-5, Q-7: document questions that opened a page about something else (159, 12-22), on the repository's own bundle.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_doc_choice_1170
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import dataclasses
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import kb                                # noqa: E402
from vcenter_mcp.config import Config                     # noqa: E402
from vcenter_mcp.roadmap import unsupported_topic         # noqa: E402
from vcenter_mcp.spec_index import ApiIndex               # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result, wire_len   # noqa: E402

REAL = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter"))
HAVE = os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL))
CAP = 2400
MISS = "문서에서 해당 내용을 찾지 못했습니다."


@unittest.skipUnless(HAVE, "the repository's document bundle is not here")
class TestThePageAboutIt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cls.svc = ToolService(Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, kb_response_chars=CAP,
                                     kb_translate="all", enable_vim=True, lean_tools=True, turn_memory="none", kb_source=REAL),
                              index, demo_dryrun.Rest())
        cls.svc.vim = demo_dryrun.Vim()

    def ask(self, question):
        out = slim_result(asyncio.run(self.svc.query(request=question, limit=15)))
        if out.get("source") == "kb":
            self.assertLessEqual(wire_len(out), CAP, question)
        return out

    def opened(self, question):
        """The title of the article or page the answer opened."""
        out = self.ask(question)
        number = str(out.get("headline") or "")
        found = re.search(r"KB (\d+)", number)
        return self.svc.kb.first_section(f"kb-{found.group(1)}").title if found else number

    def test_a_vm_that_does_not_come_up(self):
        for q in ("VM 이 재시작하지 않을 때 방법", "가상 머신이 시작되지 않을 때 방법", "VM이 재부팅되지 않을 때 해결 방법"):
            self.assertIn("Failed to Power ON Virtual Machine", self.opened(q), q)
        for q in ("VM 이 재시작하지 않고 메모리 추가하는 방법", "VM 이 재부팅되지 않도록 하는 방법", "VM 을 재시작하지 않고 메모리 추가하는 방법", "VM 을 재부팅하지 않아도 되는 방법", "호스트가 재시작하지 않을 때 방법",
                  "vCenter 서비스 재시작 방법"):
            self.assertNotIn("Failed to Power ON", self.opened(q), q)
            self.assertIsNone(kb._VM_NOT_UP.search(q), q)

    def test_a_product_or_a_cause_beside_the_vm_keeps_its_page(self):
        # QA D-2: "SDDC Manager VM" and the like left their page of the start-up chapter for a redeploy or a restore page.
        for q, page in (("SDDC Manager VM이 시작되지 않을 때 방법", "Start the SDDC Manager Appliance"),
                        ("NSX Manager VM이 시작되지 않을 때 방법", "Start the NSX Manager Nodes"),
                        ("VCF Operations VM이 시작되지 않을 때 방법", "Start VCF Operations"),
                        ("VCF Automation VM이 시작되지 않을 때 방법", "Start VCF Automation"),
                        ("NSX Edge VM이 시작되지 않을 때 방법", "Start the NSX Edge")):
            self.assertIn(page, self.opened(q), q)
        self.assertRegex(self.ask("VM이 시작되지 않을 때 vmdk lock 해결 방법")["headline"], "^KB 313833")
        for q in ("VM 이 재시작하지 않을 때 방법", "VM이 시작 안 돼요", "윈도우 VM이 재부팅되지 않을 때 해결 방법"):
            self.assertRegex(self.ask(q)["headline"], "^KB 323188", q)

    def test_a_host_that_is_off(self):
        for q in ("셧다운된 ESXi 호스트 켜는 방법", "꺼진 호스트 켜는 방법 알려줘", "ESXi 호스트 전원 켜는 방법"):
            self.assertIn("Start the ESX Hosts in a Workload Domain", self.opened(q), q)
        for q in ("서버 전원 켜는 방법", "꺼진 VM 켜는 방법", "호스트 전원 끄는 방법", "esx08 호스트 켜는 방법", "호스트가 켜지지 않을 때 방법",
                  "호스트 켜는 방법 말고 끄는 방법", "호스트 SSH 켜는 방법"):
            self.assertFalse(kb.host_start_asked(q), q)

    def test_a_name_in_capitals_is_the_page_that_writes_it(self):
        self.assertIn("TRUSTED_ROOTS", self.opened("TRUSTED_ROOTS 인증서 만료 alarm 이 떠"))
        # A name no page writes lowers nothing: the sentence is answered as without it.
        found = [[(s.heading, score) for s, score in self.svc.kb.search(f"{name} 인증서 만료 알람")] for name in ("ZZ_NO_SUCH", "zz_no_such")]
        self.assertTrue(found[0])
        self.assertEqual(found[0], found[1])

    def test_the_right_article_keeps_its_commands(self):
        # QA D-9: the Resolution stepped behind the section that lists the name.
        out = self.ask("MACHINE_SSL_CERT 교체 방법")
        self.assertRegex(out["headline"], "^KB 322249 · Resolution")
        self.assertIn("fixcerts_3_2.py replace", str(out["data"]))

    def test_an_error_beside_the_encryption_is_its_own_article(self):
        self.assertRegex(self.ask("VM 암호화 오류 key provider 연결 안 됨 해결 방법")["headline"], "^KB 313228")      # QA D-4
        for q in ("VM 암호화 실패 해결 방법", "VM 암호화 KMS 연결 실패 해결 방법", "VM 스토리지 정책 암호화 방법", "vSAN 암호화 방법", "VM 암호화 상태"):
            self.assertFalse(kb.vm_encryption_asked(q), q)
        for q in ("VM 암호화 방법", "VM 암호화 해제 방법", "가상 머신을 암호화하는 방법", "VM을 암호화하려면 어떻게 해?"):
            self.assertTrue(kb.vm_encryption_asked(q), q)

    def test_the_api_book_is_said_to_be_one(self):
        for q, page in (("VM 암호화 방법 알려줘", "p.8846"), ("VM 암호화 해제 방법", "p.8847")):
            out = self.ask(q)
            self.assertIn(page, out["headline"], q)
            self.assertRegex(out["lead"], rf"{page}[^\n]*개발자용 API 책\(vSphere Web Services API\)", q)
            self.assertIn("나머지 보여줘", out["next"], q)
        self.assertNotIn("lead", self.ask("vSAN 암호화 방법"))

    def test_one_encryption_question_is_one_page(self):
        # #1185 review P3: without "알려줘" the same question opened p.8833, how encryption protects a datacenter.
        for q in ("VM 암호화 방법", "VM 암호화 방법 알려줘", "VM 암호화하는 방법", "가상 머신을 암호화하는 방법"):
            self.assertRegex(self.ask(q)["headline"], r"p\.8846 · Encrypt an Existing Virtual Machine or Disk", q)
        for q in ("VM 암호화 해제 방법", "VM 암호화 해제 방법 알려줘"):
            self.assertRegex(self.ask(q)["headline"], r"p\.8847 · Decrypt an Encrypted Virtual Machine or Disk", q)

    def test_encrypting_a_vm(self):
        for q in ("VM 암호화 방법 알려줘", "VM 암호화 방법", "가상 머신을 암호화하는 방법"):
            self.assertRegex(self.opened(q), r"Virtual Machine", q)
        self.assertIn("vSAN", self.opened("vSAN 암호화 방법"))
        self.assertIn("Best Practices for Virtual Machine Encryption", self.opened("VM 암호화 모범 사례"))

    def test_a_best_practice_no_page_is_about(self):
        out = self.ask("storage path health best practice?")
        self.assertIn("'storage path health' 모범 사례(Best Practices)는 문서 검색과 모범 사례 쪽 제목에서 찾지 못했습니다", out["headline"])
        self.assertNotIn("Snapshot", out["headline"])
        self.assertTrue(out["headline"].startswith(MISS))            # with no rows, what the gateway reads as a miss
        self.assertEqual((out["data"], out["next"]), ([], ["모범 사례 목록 보여줘"]))
        for q in ("NUMA vCPU best practice", "iSCSI multipathing best practice"):
            self.assertTrue(self.ask(q)["headline"].startswith(MISS), q)
        self.assertIn("vSAN Networking", self.opened("vSAN networking best practices"))
        self.assertNotIn("찾지 못했습니다", str(self.ask("VMware snapshot best practice").get("headline")))

    def test_a_best_practice_that_is_there_is_not_said_to_be_missing(self):
        # QA D-3: only the titles' very words were looked for.
        for q, page in (("NTP sync best practice", "KB 318545"), ("NTP server best practices", "KB 318545"),
                        ("encrypted VMs best practice", "p.8850"), ("content migration best practice", "p.5679"),
                        ("VCSA restart best practices", "KB 378125")):
            self.assertIn(page, self.ask(q)["headline"], q)
        # The last one by the body of the page opened alone: no title has half of its words.
        for q in ("alerts tuning best practice", "clock sync best practice", "SAN LUN best practice", "security hardening best practice"):
            self.assertNotIn("찾지 못했습니다", self.ask(q)["headline"], q)

    def test_how_a_segment_is_deleted(self):
        # QA D-1: p.3157 has the order for a child and a parent segment, under a title about creating one.
        for q in ("세그먼트 삭제 방법", "세그먼트 삭제 절차", "세그먼트 지우는 방법", "세그먼트 제거하는 방법"):
            out = self.ask(q)
            self.assertRegex(out["headline"], r"p\.3157 · Creating a Child Segment", q)
            self.assertRegex(out["lead"], "제목에서 찾지 못했습니다.*자식·부모 세그먼트를 쓰는 경우의 삭제 순서", q)
            self.assertRegex(out["data"][0]["excerpt"], r"(?s)delete a child segment:.*binding maps.*delete a parent segment:.*Delete the parent segment", q)
            self.assertNotIn("없습니다", str(out), q)
        for q in ("세그먼트 삭제가 안 돼", "세그먼트 포트 삭제 방법"):
            self.assertEqual(kb.deletion_asked(q), ("", ""), q)

    def test_a_deletion_no_page_is_titled_for(self):
        for q in ("게이트웨이 삭제 방법", "T1 게이트웨이 삭제 절차 알려줘"):
            head = self.ask(q)["headline"]
            self.assertTrue(head.startswith(MISS), (q, head))
            self.assertIn("게이트웨이 삭제 절차는 쪽 제목에서 찾지 못했습니다(본문은 확인하지 않았습니다)", head)
            self.assertNotIn("없습니다", head)
        near = self.ask("T1 게이트웨이 삭제 방법")
        self.assertRegex(near["headline"], r"가장 가까운 문서는 Remove NSX Edge Nodes .* 이지만 게이트웨이 삭제 절차는 아닙니다")
        for q in ("세그먼트 삭제 실패 조치", "게이트웨이 방화벽 정책 삭제 방법", "게이트웨이 생성 방법", "게이트웨이 삭제 말고 생성 방법", "게이트웨이 삭제했어"):
            self.assertEqual(kb.deletion_asked(q), ("", ""), q)

    def test_a_deletion_page_that_is_loaded_is_opened(self):
        first = self.svc.kb.store.all_sections()[0]
        with unittest.mock.patch.object(type(self.svc.kb.store), "all_sections",
                                        return_value=[dataclasses.replace(first, heading="Delete a Tier-1 Gateway (p.1)")]):
            self.assertIsNone(self.svc.kb._no_deletion_page("게이트웨이 삭제 방법", "게이트웨이", "gateway"))

    def test_hcx_with_the_documents_loaded(self):
        # The documents answered it first, so only a loaded bundle shows whether the state question is caught before them.
        self.assertIn("읽지 못합니다", self.ask("HCX 마이그레이션 실패 있어?")["suggested_reply"])
        self.assertEqual(self.ask("HCX 마이그레이션 실패 해결 방법").get("source"), "kb")
        self.assertIn("Managing Failed or Canceled Migrations", self.opened("Managing Failed or Canceled Migrations 문서 보여줘"))

    def test_a_bundle_of_no_product(self):
        for q in ("로그 번들 수집 방법 알려줘", "로그 번들 수집 방법", "지원 번들 어디서 받아?"):
            out = self.ask(q)
            self.assertEqual(out["lead"], kb.BUNDLE_UNNAMED_LEAD, q)
            self.assertIn("vc-support", str(out["data"]), q)
            self.assertIn("vm-support", str(out["data"]), q)
            nsx, operations = out["next"]
            self.assertRegex(nsx, r"^Collect Support Bundles .*NSX \(p\.\d+\) 보여줘$", q)
            self.assertRegex(operations, r"^VCF Operations Support Bundles \(p\.\d+\) 보여줘$", q)
        for chip in out["next"]:
            self.assertIn(chip.split(" (p.")[0], self.opened(chip))
        for q in ("esx08 로그 번들 수집 방법", "로그 번들 수집 실패", "로그 번들 말고 vpxd 로그 수집 방법", "로그 번들 어디서 받았어?",
                  "로그 번들 수집 방법 그리고 hostd 로그", "로그 수집 방법"):
            self.assertIsNone(kb._BUNDLE_UNNAMED.search(q), q)


class TestStateQuestionsOfAnotherProduct(unittest.TestCase):
    def test_hcx_migrations_are_said_to_be_unread(self):
        for q in ("HCX 마이그레이션 실패 있어?", "HCX 마이그레이션 실패한 거 있어?", "HCX 마이그레이션 상태 보여줘", "hcx migration failed?",
                  # #1185 review P3: read for today and yesterday only, and not for how far it is.
                  "지난주 HCX 마이그레이션 실패 있어?", "이번 주 HCX 마이그레이션 실패 있어?", "지난 7일 HCX 마이그레이션 실패 있어?",
                  "지난 7일 동안 HCX 마이그레이션 실패 목록", "지난달 HCX 마이그레이션 실패 있었어?", "HCX 마이그레이션 진행 상황 알려줘",
                  "HCX 마이그레이션 진행 중인 거 있어?"):
            out = asyncio.run(demo_dryrun.build(2800).query(request=q))
            self.assertRegex(out["suggested_reply"], r"확인할 곳\(Where to check\)[^\n]*HCX[^\n]*읽지 못합니다", q)
            self.assertIn("실패가 없다는 뜻이 아닙니다", out["suggested_reply"], q)
        for q in ("HCX 마이그레이션 실패 해결 방법", "HCX 마이그레이션 실패 원인", "HCX 마이그레이션 방법", "HCX 마이그레이션", "HCX 설치 방법",
                  "HCX 마이그레이션 실패 시 롤백돼?", "HCX 마이그레이션 실패 말고 vMotion 실패 있어?", "마이그레이션 실패 있어?",
                  "HCX 마이그레이션 진행 방법", "HCX 마이그레이션 상태 확인 방법", "지난주 HCX 마이그레이션 실패 원인", "지난주 마이그레이션 실패 있어?"):
            topic = unsupported_topic(q)
            self.assertTrue(topic is None or topic.key != "hcx_state", q)

    def test_a_flapping_bgp_session_is_nsxs(self):
        for q in ("BGP 세션이 계속 flap 해", "BGP flap 원인", "NSX BGP 피어가 자꾸 플래핑돼"):
            self.assertEqual(asyncio.run(demo_dryrun.build(2800).query(request=q)).get("other_tool"), "nsx_query", q)
        for q in ("링크가 계속 flap 해", "vmnic flap 원인", "BGP 끊겼는데 vmnic 다운 있어?", "BGP 설정 방법"):
            topic = unsupported_topic(q)
            self.assertTrue(topic is None or topic.key != "nsx_bgp_flap", q)


if __name__ == "__main__":
    unittest.main()
