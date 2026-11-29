"""#830 O-30 (#767, review R663-1): "esxi01 모범 사례" answered a general host list.

On #663's head the general resource listing answered "esxi01 모범 사례" (a host Operations does not have) with every host
and "do not call again". On main that sentence is an honest no_match -- #650's kind-word boundary no longer reads the
"esx" of "esxi01" as the host kind -- but a kind word beside the name brought the symptom back (review R841-1:
"esxi01 호스트 모범 사례", "esxi01 host best practice" listed every host). A name and a best-practice ask beside a kind
word are no_match now too; no other object's rows, no "do not call again", and nothing read but the kind's describe.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_unknown_name_o30
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_vsan_groups as V                  # noqa: E402  the real spec and a REST fake
from product_mcp import paging                # noqa: E402

HOSTS = [{"identifier": f"h{i}", "resourceKey": {"name": f"esx{i:02d}.rainbow.lab", "resourceKindKey": "HostSystem",
                                                 "adapterKindKey": "VMWARE"}} for i in (8, 9, 10)]


class ThreeHosts(V.OpsRest):
    async def send(self, prepared):
        url = str(prepared.url).split("?")[0]
        if url.endswith("/api/resources") and prepared.method == "GET":
            return 200, {"resourceList": HOSTS}, {}
        return await super().send(prepared)


class Recorded(ThreeHosts):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def send(self, prepared):
        self.calls.append(str(prepared.url).split("?")[0])
        return await super().send(prepared)


def ask(q, rest=None):
    paging.clear()
    return asyncio.run(V.service(rest or ThreeHosts()).query(request=q, limit=20))


class ANameOperationsDoesNotHave(unittest.TestCase):

    def test_is_not_answered_with_other_objects_rows(self):
        for q in ("esxi01 모범 사례", "esxi01 vSAN 권장", "esxi08 vSAN 모범 사례", "esxi01 에 맞는 모범 사례",
                  "esx01 모범 사례", "nsx01 모범 사례", "vcf01 모범 사례"):
            with self.subTest(q=q):
                out = ask(q)
                text = str(out)
                for host in ("esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"):
                    self.assertNotIn(host, text)
                self.assertNotIn("do not call again", text)

    def test_is_no_match_with_a_kind_word_too_and_reads_nothing_else(self):
        for q in ("esxi01 모범 사례", "esxi01 vSAN 권장", "esxi01 호스트 모범 사례", "esxi01 host best practice",
                  "esxi01 호스트의 모범 사례 알려줘", "호스트 esxi01 모범 사례", "ESXi 호스트 esxi01 권장 사항",
                  "esxi01 클러스터 모범 사례", "esxi01 데이터스토어 권장", "esxi01 말고 다른 호스트 모범 사례",
                  "esx08 호스트 모범 사례", "ks-mgmt-cl09 클러스터 best practices"):
            with self.subTest(q=q):
                rest = Recorded()
                out = ask(q, rest)
                self.assertEqual(out.get("error"), "no_match")
                for host in ("esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"):
                    self.assertNotIn(host, str(out))
                # With the score floor off (the test config) a ranked guess would be read: only describe calls here.
                self.assertTrue(all("/adapterkinds/" in url for url in rest.calls), rest.calls)

    def test_every_other_sentence_is_mains_byte_for_byte(self):
        # Review R841r2-1·2·3: the check stood before the asked-attribute answers, so "esx08 호스트 유지보수 모드 권장
        # 사항" lost main's vCenter pre-check pointer and "esx08 호스트 펌웨어 권장 버전" its "'버전' 정보: … 0건"; and
        # nothing held the sentences without a name (or with a version word, no object) to main's answer.
        import json
        import product_mcp.tools as T
        for q in ("esx08 호스트 유지보수 모드 권장 사항", "esx08 host maintenance mode best practice",
                  "esx08 호스트를 유지보수 모드로 넣을 때 권장 사항", "esx08 호스트 유지보수모드 권장사항",
                  "ks-mgmt-cl01 클러스터 유지보수 권장", "esx08 호스트 펌웨어 권장 버전", "vm01 VM 스냅샷 권장 보관 기간",
                  "ks-mgmt-cl01 클러스터 용량 권장", "클러스터 권장 사항 알려줘", "운영 클러스터 권장 사항",
                  "호스트 모범 사례 알려줘", "ESXi8 호스트 권장 사항", "x86 호스트 권장 사항", "TLS1.2 호스트 권장 설정",
                  "호스트 목록", "esx08 호스트 목록", "esx08 말고 다른 호스트 목록", "호스트 유지보수 모드 권장 사항"):
            with self.subTest(q=q):
                got = json.dumps(ask(q), ensure_ascii=False, sort_keys=True, default=str)
                real = T._NAMED_ADVICE
                T._NAMED_ADVICE = lambda request: False
                try:
                    want = json.dumps(ask(q), ensure_ascii=False, sort_keys=True, default=str)
                finally:
                    T._NAMED_ADVICE = real
                self.assertEqual(got, want)

    def test_recommend_is_an_advice_word_too(self):
        for q in ("esxi01 host recommendations", "esxi01 호스트 recommend"):
            with self.subTest(q=q):
                self.assertEqual(ask(q).get("error"), "no_match")

    def test_a_listing_without_the_advice_ask_still_lists(self):
        for q in ("호스트 목록", "호스트 목록 보여줘"):
            with self.subTest(q=q):
                self.assertIn("esx08.rainbow.lab", str(ask(q)))


if __name__ == "__main__":
    unittest.main()
