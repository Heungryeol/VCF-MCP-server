"""#704 Q704-1: Ops 는 vCenter 가 VMkernel 표로 받는 MTU 문장만 vcenter_query 로 넘긴다.

같은 판정을 두 사본이 한다: Operations(alert_checks.asks_vmk_mtu -- 넘길지)와 vCenter(vim_client.match_fleet_query --
host_vmk 인지). 게이트웨이는 문장을 그대로 옮기므로, Ops 가 넘긴 문장을 vCenter 가 host_vmk 로 읽지 않으면 다른 질문의 답이
ok 로 나간다: "vMotion NIC MTU 보여줘" 는 네트워크 목록, "esx08 MTU vMotion" 은 esx08 의 VM 47대, "vMotion host MTU" 는
호스트 목록이었다(39260d6 QA). 이 시험은 Ops 가 넘기는 문장을 vCenter 의 실제 판정에 넣어 두 사본이 몰래 어긋나지 않게 한다.
vCenter 소스는 이 checkout 의 형제(servers/vcenter-mcp/src)를 맨 앞에 둔다 -- 다른 checkout 의 editable 설치를 읽지 않게.
그 디렉터리가 없을 때(Ops 만 따로 묶음)만 건너뛴다. CI 에는 있다.

#704 Q704-1: Ops hands an MTU sentence to vcenter_query only when vCenter takes it as the VMkernel table.

Two copies decide the same thing: Operations (alert_checks.asks_vmk_mtu -- hand over or not) and vCenter
(vim_client.match_fleet_query -- host_vmk or not). The gateway moves the sentence unchanged, so a sentence Ops hands
over that vCenter does not read as host_vmk becomes vCenter's answer to something else: "vMotion NIC MTU 보여줘" got the
network list, "esx08 MTU vMotion" esx08's 47 VMs, "vMotion host MTU" the host list, all as ok answers (QA on 39260d6).
These tests feed what Ops hands over into vCenter's real matcher, so the two copies cannot drift apart unseen.

vCenter's source is this checkout's sibling (servers/vcenter-mcp/src), put first so an editable install of another
checkout is not what is read. Skipped only when that directory is absent (Ops packaged alone); CI has it.

Run with:  cd servers/vcf-ops-mcp/tests && PYTHONPATH=../src:. python -m unittest test_vmotion_mtu_contract_704
"""
from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

from product_mcp import alert_checks                        # noqa: E402

VC_SRC = os.path.abspath(os.path.join(HERE, "..", "..", "vcenter-mcp", "src"))
if os.path.isdir(VC_SRC):
    sys.path.insert(0, VC_SRC)
    # 형제가 있는데 import 가 실패하면 조용한 건너뜀이 아니라 실패다.
    # No try/except: with the sibling present an import failure is a failure, not a quiet skip.
    from vcenter_mcp import vim_client                      # noqa: E402
else:                                                       # pragma: no cover - Ops packaged without vCenter
    vim_client = None

import asyncio                                               # noqa: E402
from unittest import mock                                    # noqa: E402

from product_mcp import paging, slowchart                    # noqa: E402
import test_metric_named_638 as M                            # noqa: E402
import test_slowdown as S                                    # noqa: E402


def ask(said):
    """ops_query 의 서비스(ToolService.query)를 직접 부른다: (답, 지표를 읽은 객체 id). fastmcp Client 로 부르는 test_name_rows_658.call
    은 test_smoke 뒤에 돌면 초기화가 "Invalid request parameters" 로 실패한다(discover 순서에서 이 파일은 test_smoke 뒤다).
    ops_query's service (ToolService.query) called directly: (answer, ids whose stats were read). Through fastmcp's
    Client (test_name_rows_658.call) the session's initialize fails with "Invalid request parameters" once test_smoke
    has run, and discover runs this file after it."""
    client = M.MetricLab()
    svc = S.lab_service(client)
    paging.clear()
    slowchart.clear()
    with mock.patch("product_mcp.slowdown.time.time", return_value=S.NOW / 1000.0), \
            mock.patch("product_mcp.slowchart.time.time", return_value=S.NOW / 1000.0):
        out = asyncio.run(svc.query(request=said))
    return out, client.read

# Ops 가 넘기고 vCenter 가 VMkernel 표로 답하는 문장(그 표를 지켜야 하는 이웃).
# Sentences Ops hands over and vCenter answers with the VMkernel table (the neighbours that must keep it).
HANDED = (
    ("vMotion MTU 보여줘", ""), ("esx08 vMotion MTU 보여줘", ""), ("ks-mgmt-cl01 vMotion MTU 확인해줘", ""),
    ("vMotion MTU 9000 맞아?", ""), ("vMotion MTU 가 다른 호스트 찾아줘", ""), ("vMotion 어댑터 MTU 보여줘", ""),
    ("management vMotion MTU 보여줘", ""), ("esx08 vMotion 어댑터 MTU", ""), ("vMotion 어댑터의 MTU 보여줘", ""),
    ("vMotion MTU 정상인지 클러스터별", ""), ("vMotion MTU 보여줘", "esx08"), ("vMotion, MTU 보여줘", ""),
    ("esx08 VMkernel MTU 보여줘", ""), ("vmk1 MTU 보여줘", ""), ("esx08 vMotion VMkernel MTU 보여줘", ""),
    ("ks-mgmt-cl01 vMotion VMkernel MTU 보여줘", ""),
)
# vMotion 이 있지만 MTU 바로 앞이 아니다: vCenter 는 VMkernel 표로 읽지 않으므로 Ops 는 칩(그렇게 읽히는 문장)이 있는 안내로
# 답한다. 앞의 넷은 39260d6 에서 엉뚱한 ok 답이었다.
# vMotion is in the sentence but not right before MTU: vCenter does not read these as the VMkernel table, so Ops
# answers with the notice whose chip does read so. The first four were wrong ok answers on 39260d6.
NOT_HANDED = (
    "vMotion NIC MTU 보여줘", "esx08 vMotion nic MTU 보여줘", "esx08 MTU vMotion", "vMotion host MTU",
    "vMotion 포트 MTU 확인", "MTU vMotion 보여줘", "vMotion 의 MTU", "vMotion 트래픽 MTU 확인", "vMotion 포트 MTU 보여줘",
    "vMotion nic MTU", "vMotion nics MTU", "vMotion 인터페이스 MTU", "vMotion adapter MTU", "vMotion interface MTU",
    "vMotion port MTU", "vMotion management MTU", "vMotion 이랑 management MTU", "vMotion provisioning MTU 보여줘",
    "vMotion 별 MTU", "vMotion 과 vSAN MTU 비교해줘",
)


def vc_key(sentence):
    found = vim_client.match_fleet_query(sentence)
    return found.key if found else None


@unittest.skipIf(vim_client is None, "servers/vcenter-mcp/src is not in this checkout")
class TestOpsHandsOverOnlyWhatVcenterTakes(unittest.TestCase):

    def test_vcenter_is_this_checkouts(self):
        self.assertTrue(os.path.abspath(vim_client.__file__).startswith(VC_SRC), vim_client.__file__)

    def test_every_listed_neighbour_is_handed_and_is_vcenters_vmkernel_table(self):
        for said, name in HANDED:
            with self.subTest(said=said, name=name):
                moved = alert_checks.handover(said, name)
                self.assertEqual((moved or {}).get("other_tool"), "vcenter_query", moved)
                self.assertEqual(vc_key(said), "host_vmk")

    def test_whatever_is_handed_over_is_vcenters_vmkernel_table(self):
        # 적은 문장만이 아니라 대상·MTU 구절·끝말의 모든 조합에서, Ops 가 넘기는 것은 vCenter 에서 host_vmk 여야 한다.
        # Not only the listed sentences: every combination of a target, an MTU phrase and an ending that Ops hands
        # over must be host_vmk at vCenter (the gateway sends the sentence unchanged).
        targets = ("", "esx08 ", "ks-mgmt-cl01 ", "management ", "vmotion-test01 ", "esx08-vmotion ", "호스트 ")
        phrases = ("vMotion MTU", "vMotion NIC MTU", "MTU vMotion", "vMotion 의 MTU", "vMotion 어댑터 MTU",
                   "vMotion 어댑터의 MTU", "vMotion adapter MTU", "vMotion host MTU", "VMkernel MTU", "vmk1 MTU",
                   "vMotion VMkernel MTU", "vMotion, MTU", "vMotion 포트 MTU", "vSAN vMotion MTU", "vMotion vSAN MTU",
                   "vmotion mtu", "VMOTION MTU", "MTU", "vMotion 과 vSAN MTU")
        endings = ("", " 보여줘", " 확인해줘", " 9000 맞아?", " 가 다른 호스트 찾아줘", " 값 알려줘", " vMotion")
        handed = 0
        for t in targets:
            for p in phrases:
                for e in endings:
                    said = f"{t}{p}{e}"
                    moved = alert_checks.handover(said)
                    if (moved or {}).get("other_tool") != "vcenter_query":
                        continue
                    handed += 1
                    with self.subTest(said=said):
                        self.assertEqual(vc_key(said), "host_vmk")
        self.assertGreater(handed, 100)          # 빈 검사가 아니다 / the check is not vacuous

    def test_vmotion_away_from_mtu_is_not_handed_and_its_chip_is_vcenters(self):
        for said in NOT_HANDED:
            with self.subTest(said=said):
                self.assertFalse(alert_checks.asks_vmk_mtu(said))
                moved = alert_checks.handover(said)
                self.assertEqual((moved or {}).get("topic"), "mtu", moved)
                self.assertFalse({"other_tool", "redirect", "owner"} & set(moved), moved)
                chip, = moved["next"]
                # 칩은 Ops 가 넘기는 문장이고 vCenter 가 표로 읽는다. / The chip is handed over and vCenter reads it as the table.
                self.assertTrue(alert_checks.asks_vmk_mtu(chip), chip)
                self.assertEqual(vc_key(chip), "host_vmk")

    def test_a_name_between_vmotion_and_mtu_is_read_as_written(self):
        # 게이트웨이는 사용자가 쓴 문장을 넘긴다 -- name 인자를 지운 문장에서 vMotion 과 MTU 가 붙어 보여도 vCenter 에는 붙어 있지 않다
        # (뮤테이션 M27). / The gateway hands over the sentence as written: taking the name argument out must not put
        # vMotion next to MTU, since vCenter gets the sentence with the name in it (mutation M27).
        for said, name in (("vMotion esx08 MTU 보여줘", "esx08"), ("vMotion ks-mgmt-cl01 MTU 확인해줘", "ks-mgmt-cl01"),
                           ("vMotion 운영서버 MTU 보여줘", "운영서버")):
            with self.subTest(said=said, name=name):
                self.assertNotEqual(vc_key(said), "host_vmk")
                moved = alert_checks.handover(said, name)
                self.assertNotEqual((moved or {}).get("other_tool"), "vcenter_query", moved)
        # 이름이 앞에 있으면 넘긴다. / With the name in front it is handed over.
        self.assertEqual(alert_checks.handover("esx08 vMotion MTU 보여줘", "esx08")["other_tool"], "vcenter_query")

    def test_the_wrong_ok_answers_are_the_notice_through_the_tool(self):
        for said in NOT_HANDED[:4]:
            with self.subTest(said=said):
                out, read = ask(said)
                self.assertEqual((out.get("error"), out.get("topic")), ("not_available_yet", "mtu"), out)
                self.assertNotIn("other_tool", out)
                self.assertEqual(read, [])


@unittest.skipIf(vim_client is None, "servers/vcenter-mcp/src is not in this checkout")
class TestANameWithVmotionInIt(unittest.TestCase):
    """vmotion-test01 은 객체 이름이지 서비스가 아니다 -- "vmotion" 은 낱말 전체일 때만 센다(뮤테이션 M21).
    vmotion-test01 is an object's name, not the service: "vmotion" counts only as a whole word (mutation M21)."""

    def test_a_vmotion_name_before_mtu_is_not_handed(self):
        for said, name in (("vmotion-test01 MTU 보여줘", ""), ("vmotion-test01 MTU 보여줘", "vmotion-test01"),
                           ("MTU 보여줘", "vmotion-test01"), ("vmotion01 MTU 확인해줘", ""), ("esx08-vmotion MTU 보여줘", ""),
                           ("vmotion-pg MTU 보여줘", ""), ("vmotion_lab MTU 보여줘", "")):
            with self.subTest(said=said, name=name):
                self.assertFalse(alert_checks.asks_vmk_mtu(said, name))
                moved = alert_checks.handover(said, name)
                self.assertNotEqual((moved or {}).get("other_tool"), "vcenter_query", moved)

    def test_through_the_tool_the_name_gets_the_notice_with_its_name_in_the_chip(self):
        out, read = ask("vmotion-test01 MTU 보여줘")
        self.assertEqual((out.get("error"), out.get("topic")), ("not_available_yet", "mtu"), out)
        self.assertEqual(out["next"], ["vmotion-test01 VMkernel MTU 보여줘"])
        self.assertEqual(vc_key(out["next"][0]), "host_vmk")
        self.assertEqual(read, [])


if __name__ == "__main__":
    unittest.main()
