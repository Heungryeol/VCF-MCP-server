"""\"현재 스토리지 정책은?\" is the storage-policy list, not the datastore space table (dev-b, #443).

"스토리지" alone is "storage datastore" in the Korean glossary, so the datastore list tied the policy list and won on the shorter
path: the answer was a space table. And in English the policy list was headed "2대를 표시합니다" (대 is for machines).
Now "스토리지 정책" is its own term, the headline counts policies in 개, and a spec without /storage/policies says that the list
is not read instead of showing datastores.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_storage_policy_443
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import demo_dryrun as D                                          # noqa: E402
from vcenter_mcp.spec_index import ApiIndex, expand_korean       # noqa: E402
from vcenter_mcp.tools import asks_storage_policy_list           # noqa: E402

POLICIES = "get_api_vcenter_storage_policies"
SENTENCES = ["현재 스토리지 정책은?", "스토리지 정책 목록 보여줘", "스토리지정책 알려줘", "저장소 정책 목록", "storage policies"]


def ask(sentence, svc=None):
    svc = svc or D.build(2800)
    return D.slim_result(asyncio.run(svc.query(request=sentence, limit=20)))


def service_without_policies():
    spec = copy.deepcopy(D.SPEC)
    spec["paths"].pop("/api/vcenter/storage/policies", None)
    svc = D.build(2800)
    index = ApiIndex()
    index.add_spec(spec, "vcenter")
    svc.index = index
    return svc


class StoragePolicyList(unittest.TestCase):

    def test_the_policy_list_is_what_answers(self):
        for sentence in SENTENCES:
            out = ask(sentence)
            self.assertEqual((out.get("used") or {}).get("op_id"), POLICIES, sentence)
            self.assertIn("vSAN Default Storage Policy", str(out.get("data")), sentence)

    def test_policies_are_counted_in_gae_not_dae(self):
        for sentence in SENTENCES:
            head = ask(sentence).get("headline") or ""
            self.assertIn("스토리지 정책 2개", head, sentence)
            self.assertNotIn("대를", head, sentence)

    def test_the_datastore_list_is_still_the_datastore_list(self):
        for sentence in ("데이터스토어 목록", "스토리지 용량 보여줘", "저장소 목록"):
            out = ask(sentence)
            self.assertEqual((out.get("used") or {}).get("op_id"), "get_api_vcenter_datastore", sentence)

    def test_the_glossary_keeps_the_longer_key(self):
        self.assertIn("policy", " ".join(expand_korean("스토리지 정책", api=True)))
        self.assertNotIn("datastore", " ".join(expand_korean("스토리지 정책", api=True)))
        self.assertIn("datastore", " ".join(expand_korean("스토리지 목록", api=True)))

    def test_the_knowledge_base_does_not_get_the_api_words(self):
        # QA of #446: kb.py takes expand_korean(request) without `api`; with "policy" in, "스토리지 정책 생성 방법" opened the
        # PbmService Java snippet (p.9058) instead of the manual (p.2710). Its tokens stay what they were before #446.
        for sentence in ("스토리지 정책 생성 방법", "스토리지 정책 적용 방법", "VM 스토리지 정책 만드는 방법"):
            plain = expand_korean(sentence)
            self.assertNotIn("policies", plain, sentence)
            self.assertIn("datastore", plain, sentence)

    def test_which_sentences_ask_for_the_list(self):
        for sentence in SENTENCES:
            self.assertTrue(asks_storage_policy_list(sentence), sentence)
        for sentence in ("FTT 1 정책 VM 목록", "RAID-5 정책 쓸 수 있어?", "스토리지 용량 보여줘", "데이터스토어 목록",
                         "VCF 9.1 에서 vSAN 스토리지 정책 바꾸는 방법", "스토리지 정책 어떻게 만들어?", "how to change the storage policy"):
            self.assertFalse(asks_storage_policy_list(sentence), sentence)

    def test_without_the_path_it_says_the_list_is_not_read(self):
        for sentence in SENTENCES:
            out = ask(sentence, service_without_policies())
            head = out.get("headline") or ""
            self.assertIn("읽지 않습니다", head, sentence)
            self.assertIn("VM Storage Policies", head, sentence)
            self.assertNotIn("table", str(out.get("data")), sentence)

    def test_the_clients_menu_name_is_the_policy_list_too(self):
        # QA of #446: "VM Storage Policies 보여줘" went to the VM list (188 VMs) on the word VM.
        for sentence in ("VM Storage Policies 보여줘", "VM 스토리지 정책 목록", "vm storage policies"):
            out = ask(sentence)
            self.assertEqual((out.get("used") or {}).get("op_id"), POLICIES, sentence)
            self.assertIn("스토리지 정책 2개", out.get("headline") or "", sentence)

    def test_compliance_is_said_not_to_be_read(self):
        # QA of #446: "스토리지 정책 준수 여부" listed the names and was silent about the compliance.
        for sentence in ("스토리지 정책 준수 여부 알려줘", "storage policy compliance", "VM 스토리지 정책 위반 있어?"):
            out = ask(sentence)
            head = out.get("headline") or ""
            self.assertEqual((out.get("used") or {}).get("op_id"), POLICIES, sentence)
            self.assertIn("스토리지 정책 2개", head, sentence)
            self.assertIn("준수(compliance) 여부", head, sentence)
            self.assertIn("읽지 않습니다", head, sentence)
        self.assertNotIn("준수", ask("현재 스토리지 정책은?").get("headline") or "")

    def test_the_vm_policy_and_verdict_sentences_keep_their_own_answers(self):
        self.assertIn("PBM", ask("FTT 1 정책 VM 목록").get("headline") or "")
        self.assertIn("RAID-5", ask("RAID-5 정책 쓸 수 있어?").get("headline") or "")


    def test_the_bundled_spec_carries_the_policy_list(self):
        for rel in (("..", "specs", "mini-vcenter.yaml"), ("fixtures", "mini-vcenter.yaml")):
            index = ApiIndex()
            index.load_path(os.path.join(HERE, *rel))
            self.assertIn(POLICIES, index.operations, rel)


if __name__ == "__main__":
    unittest.main()
