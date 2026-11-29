"""#485: a vCenter object id is not a VM NSX does not know, and "the firewall is unlikely the cause" is not said lightly.

"dvportgroup-4544에 연결된 세그먼트와 방화벽 정책 확인" (the agent lifted the id from a vCenter answer, 159 11-11) went
to the two-VM firewall check, which read the id as a VM name missing from the NSX inventory and concluded "통신 문제가
DFW 규칙 때문일 가능성은 낮습니다" -- on a lab where a DFW rule did block the two VMs. And the chip asked "dvportgroup-4544
는 어느 호스트에서 돌고 있어?".

  - a vCenter managed-object id (dvportgroup-N, network-N, domain-cN, datastore-N ...) is said to be one, and the answer
    asks for the two VM names;
  - a name NSX nearly lists (a typo: web-1 for web-01) is a name to check -- no conclusion, and the chip is the same
    question with the listed names;
  - only a name with nothing like it in the inventory keeps "NSX 가 모르는 VM ... 가능성은 낮습니다";
  - a VM is named by its whole name: "web-011" does not name web-01.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_dfw_object_id_485
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from nsx_mcp.query import _VC_OBJECT_ID, _vms_named  # noqa: E402
from nsx_mcp.tools import slim_result                # noqa: E402

UNLIKELY = "가능성은 낮습니다"


def _ask(request):
    return slim_result(asyncio.run(demo_dryrun.build().query(request=request)))


class TestAVCenterObjectIdIsNotAVm(unittest.TestCase):

    def test_the_issue_sentence(self):
        out = _ask("dvportgroup-4544에 연결된 세그먼트와 방화벽 정책 확인")
        head = out["headline"]
        self.assertIn("'dvportgroup-4544' 는 vCenter 의 개체 번호(분산 포트그룹)이지 VM 이름이 아닙니다", head)
        self.assertIn("어느 VM 두 대인지 이름을 알려 주세요", head)
        self.assertNotIn(UNLIKELY, head)
        self.assertNotIn("NSX 인벤토리에", head)
        self.assertFalse([q for q in out["next"] if "dvportgroup" in q], out["next"])

    def test_which_words_are_object_ids(self):
        for tok in ("dvportgroup-4544", "network-12", "domain-c8", "domain-s26", "datastore-15", "dvs-21", "resgroup-9",
                    "datacenter-3", "group-v3"):
            with self.subTest(tok=tok):
                self.assertTrue(_VC_OBJECT_ID.match(tok))
        # VMs are really called vm-01 and host-01; names with a kind word inside stay names
        for tok in ("vm-01", "host-42", "web-01", "network-prod-01", "datastore-esx08-1", "dvportgroup-mgmt"):
            with self.subTest(tok=tok):
                self.assertFalse(_VC_OBJECT_ID.match(tok))

    def test_two_object_ids_name_their_kinds(self):
        head = _ask("network-12 와 datastore-15 사이 방화벽 규칙 때문에 통신 안 돼?")["headline"]
        self.assertIn("'network-12' · 'datastore-15' 는 vCenter 의 개체 번호(네트워크 · 데이터스토어)", head)


class TestWhenTheFirewallIsSaidToBeUnlikely(unittest.TestCase):

    def test_a_typo_is_a_name_to_check(self):
        out = _ask("web-1 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        head = out["headline"]
        self.assertIn("'web-1' 가 없습니다 ('db-01' 는 있음)", head)
        self.assertIn("비슷한 이름: web-01", head)
        self.assertIn("이름을 확인해 다시 물어봐 주세요", head)
        self.assertNotIn(UNLIKELY, head)
        self.assertEqual(out["next"][0], "db-01 과 web-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        # the chip is answered: the rules between the two
        again = _ask(out["next"][0])
        self.assertIn("걸리는 분산 방화벽 규칙", again["headline"])

    def test_a_name_with_nothing_like_it_keeps_the_conclusion(self):
        out = _ask("web-01 과 bvx-mcp 가 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertIn(UNLIKELY, out["headline"])
        self.assertIn("bvx-mcp 는 어느 호스트에서 돌고 있어?", out["next"])

    def test_a_shared_suffix_is_not_a_typo(self):
        # vm-01 and db-01 share "-01" (difflib 0.6): listed as similar, but not close enough to take the conclusion away
        out = _ask("vm-01 과 web-01 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertIn(UNLIKELY, out["headline"])


class TestAVmIsNamedByItsWholeName(unittest.TestCase):

    VMS = [{"display_name": "web-01", "external_id": "1"}, {"display_name": "db-01", "external_id": "2"}]

    def test_a_longer_word_does_not_name_the_shorter_vm(self):
        self.assertEqual(_vms_named("web-011 과 db-011 통신 안 돼", "", self.VMS), [])
        self.assertEqual(_vms_named("xweb-01 통신", "", self.VMS), [])

    def test_a_particle_or_a_dot_may_follow(self):
        self.assertEqual([v["name"] for v in _vms_named("web-01과 db-01이 통신이 안 돼", "", self.VMS)], ["web-01", "db-01"])
        self.assertEqual([v["name"] for v in _vms_named("web-01.lab.local 과 DB-01, 통신", "", self.VMS)], ["web-01", "db-01"])

    def test_the_answer_reports_the_longer_names_as_unknown(self):
        head = _ask("web-011 과 db-011 통신 안 되는데 방화벽 규칙 때문이야?")["headline"]
        self.assertIn("'web-011' · 'db-011' 가 없습니다", head)
        self.assertNotIn("걸리는 분산 방화벽 규칙", head)


class TestAdminQa502Leftovers(unittest.TestCase):
    """#502 QA ("다듬어 주시면 좋을 것"): a listed FQDN asked by its short name, the FQDN of a name already found, and
    ESXi's local datastore "datastore1" asked as if it were a VM."""

    VMS = [{"display_name": "erp-01.rainbow.lab", "external_id": "e1"}, {"display_name": "web-01", "external_id": "w1"}]

    def _missing(self, request):
        from types import SimpleNamespace
        from nsx_mcp.query import _dfw_names_missing
        return _dfw_names_missing(SimpleNamespace(key="dfw_between"), request, "", self.VMS, _vms_named(request, "", self.VMS))

    def test_the_short_name_of_a_listed_fqdn_is_that_vm_not_a_conclusion(self):
        out = self._missing("erp-01 과 web-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertNotIn(UNLIKELY, out["headline"])
        self.assertIn("이름을 확인해 다시 물어봐 주세요", out["headline"])
        self.assertIn("erp-01.rainbow.lab", out["next"][0])

    def test_a_name_with_nothing_like_it_keeps_the_conclusion(self):
        self.assertIn(UNLIKELY, self._missing("web-01 과 zzz-99 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")["headline"])

    def test_the_fqdn_of_a_name_already_found_is_not_an_unknown_name(self):
        head = _ask("web-01.lab.local 과 zzz-99 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")["headline"]
        self.assertIn("NSX 인벤토리에 'zzz-99' 가 없습니다 ('web-01' 는 있음)", head)
        self.assertNotIn("web-01.lab.local", head)

    def test_an_esxi_local_datastore_is_no_vm(self):
        out = _ask("datastore1 에 있는 VM 들 통신 안 되는데 방화벽 확인")
        self.assertIn("데이터스토어 이름이면 VM 이름이 아닙니다", out["headline"])
        self.assertNotIn(UNLIKELY, out["headline"])


if __name__ == "__main__":
    unittest.main()


class TestQaFixesForPr502(unittest.TestCase):
    """#502 QA (admin): what the whole-name match broke and what the typo rule missed."""

    def test_arrows_between_two_names_name_both_vms(self):
        # main answered these with the rule table; the whole-name match read "web-01->" as an unknown "web-01-"
        for q in ("web-01->db-01 통신이 안 되는데 방화벽 규칙 확인해줘",
                  "web-01-->db-01 접속 안 됨 방화벽 확인",
                  "db-01<-web-01 통신이 안 되는데 방화벽 규칙 확인해줘",
                  "web-01=>db-01 통신 안 되는데 방화벽 확인"):
            with self.subTest(q=q):
                head = _ask(q)["headline"]
                self.assertNotIn("NSX 인벤토리에", head)
                self.assertNotIn("어느 VM 두 대인지", head)
                self.assertNotIn(UNLIKELY, head)

    def test_two_names_joined_by_a_hyphen_are_two_vms(self):
        head = _ask("web-01-db-01 구간 통신 안 되는데 방화벽 확인")["headline"]
        self.assertNotIn(UNLIKELY, head)
        self.assertNotIn("NSX 인벤토리에", head)

    def test_a_vm_suffix_glued_to_the_name(self):
        head = _ask("web-01VM 과 db-01VM 통신 방화벽 확인")["headline"]
        self.assertNotIn("NSX 인벤토리에", head)

    def test_an_upper_case_typo_is_a_typo(self):
        out = _ask("WEB-1 과 DB-01 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertNotIn(UNLIKELY, out["headline"])
        self.assertIn("web-01", out["headline"])
        self.assertIn("db-01 과 web-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘", out["next"])

    def test_a_sibling_number_gets_no_chip_for_the_sibling(self):
        out = _ask("web-08 과 db-01 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertFalse([q for q in out["next"] if "web-07" in q or "web-01" in q], out["next"])
        self.assertIn("web-08 는 어느 호스트에서 돌고 있어?", out["next"])

    def test_a_segment_name_draws_no_firewall_conclusion(self):
        out = _ask("seg-web 에 연결된 세그먼트와 방화벽 정책 확인")
        self.assertNotIn(UNLIKELY, out["headline"])
        self.assertIn("VM 이름이 아닙니다", out["headline"])
        self.assertIn("세그먼트 목록 보여줘", out["next"])
        self.assertFalse([q for q in out["next"] if "호스트에서 돌고" in q], out["next"])

    def test_a_port_group_id_points_at_the_segment_list(self):
        out = _ask("dvportgroup-4544에 연결된 세그먼트와 방화벽 정책 확인")
        self.assertIn("세그먼트 목록 보여줘", out["next"])
        self.assertIn("같은 이름의 포트그룹", out["headline"])

    def test_object_id_shape_is_narrow(self):
        # an ESXi local datastore's default name and a VM really called network-01 are names, not object ids
        for tok in ("datastore1", "network-01", "dvs-0"):
            with self.subTest(tok=tok):
                self.assertFalse(_VC_OBJECT_ID.match(tok))
        self.assertTrue(_VC_OBJECT_ID.match("resgroup-v12"))

    def test_the_vm_found_beside_an_object_id_is_said(self):
        head = _ask("dvportgroup-4544 와 web-01 사이 방화벽 규칙 때문에 통신 안 돼?")["headline"]
        self.assertIn("web-01", head)
