"""#204 item 4: a default, a checklist and a configuration maximum are the manual's, not a row of this environment.

    계정 잠금 임계값 기본값 알려줘                         -> the last 24 hours of failed logins
    ESXi 유지보수 모드 진입 전 점검 항목 알려줘             -> "전체 4대 중 0대가 해당합니다"
    Tier-0 게이트웨이 당 BGP 피어 최대 개수 알려줘          -> "전체 1개입니다"

The ladder had no word for any of them, so 알려줘 (a rows word) decided -- and in the first two a live route matched
(login_failures, host_state), which wins over the documents whenever sweep_beats_kb() is true. So the fix has two
halves, and a test for each: wants_kb() reads them as a document (rung 6, `_product_fact`), and sweep_beats_kb() no
longer lets a matching route take them back.

Three narrow shapes only: 기본값/디폴트 asked for, 점검·확인·체크 항목, 최대 개수 / N당 최대 /
configuration maximum. 종류, 방식, 범위, 임계값 alone, 사전 점검 / 체크리스트 and 최대 사용률 are NOT here: "데이터스토어 종류 알려줘" is as likely
a question about this environment. The classes below pin both sides:

  * ProductFacts       the sentences that become document questions (and stop being swept by a live route)
  * StayLive           the neighbours that share a word with them and must not move
  * LeftOpen           the #204 item 4 sentences this does not take, for admin to decide (each is a different word)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_product_fact
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import sweep_beats_kb, wants_kb   # noqa: E402

# admin's three (measured on dev/1103 5943e51, #204 comment 2026-11-05) and their siblings.
PRODUCT_FACTS = (
    "계정 잠금 임계값 기본값 알려줘",
    "ESXi 유지보수 모드 진입 전 점검 항목 알려줘",
    "Tier-0 게이트웨이 당 BGP 피어 최대 개수 알려줘",
    "vCenter 세션 타임아웃 기본값이 뭐야?",
    "SSO 로그인 실패 잠금 기본값은?",
    "vSAN 디폴트 값 알려줘",
    "업그레이드 전 확인 항목 알려줘",
    "vSphere 클러스터당 최대 호스트 개수 알려줘",
    "NSX 세그먼트 최대 지원 개수 알려줘",
    "VCF 9.1 configuration maximums 알려줘",
)
# Words the shapes above share with questions about this environment: these keep the live answer.
STAY_LIVE = (
    "점검 필요한 호스트 알려줘",             # 점검, but not 점검 항목
    "최대 사용률 높은 호스트 알려줘",        # 최대, but a metric
    "CPU 사용률 최대 호스트 보여줘",
    "호스트 CPU 최댓값 알려줘",
    "데이터스토어 최대 용량 보여줘",
    "VM 최대 메모리 사용량 알려줘",
    "VM 개수 알려줘",
    "호스트당 VM 개수 알려줘",               # 당, but no 최대
    "VM 목록 알려줘",
    "기본값 아닌 DRS 설정 보여줘",           # 기본값, but not asked for
    # A sentence that says it is about now, or names an object of this environment, is a question about the environment.
    "현재 기본값과 다른 설정 알려줘",
    "지금 점검 항목 결과 알려줘",
    "우리 환경 점검 항목 알려줘",
    "esx11 점검 항목 알려줘",
    "esx09 최대 개수 알려줘",
)
# "사전 점검" is also what this environment's own pre-checks are called (vsan/precheck, vCenter backup, HA host, datastore):
# a first cut that took 사전 점검 and 체크리스트 flipped five such labels of the repo's own fixtures to the documents.
LIVE_PRECHECK = (
    "ESXi 호스트 사전 점검 체크리스트",
    "vSphere HA 호스트 사전 점검",
    "데이터스토어 사전 점검",
    "vCenter 백업 사전 점검",
)
# Item 4's other sentences. Each is a different word and each could be a question about this environment
# ("데이터스토어 종류"): left as they are until admin decides which are the manual's.
LEFT_OPEN = (
    "NSX 알람 심각도 종류 알려줘",
    "vCenter 인증서 종류 알려줘",
    "리소스 풀 공유값 계산 방식 알려줘",
    "데이터스토어 종류 알려줘",
    "업그레이드 사전 점검 체크리스트 알려줘",     # the manual's, but 사전 점검 is the environment's own word too
)


class ProductFacts(unittest.TestCase):
    def test_each_becomes_a_document_question(self):
        for q in PRODUCT_FACTS:
            with self.subTest(q):
                self.assertTrue(wants_kb(q), q)

    def test_and_a_matching_live_route_no_longer_takes_it_back(self):
        # login_failures and host_state matched the first two; wants_kb alone left them as tables.
        for q in PRODUCT_FACTS:
            with self.subTest(q):
                self.assertFalse(sweep_beats_kb(q), q)


class StayLive(unittest.TestCase):
    def test_neighbours_sharing_a_word_stay_live(self):
        for q in STAY_LIVE:
            with self.subTest(q):
                self.assertFalse(wants_kb(q), q)

    def test_and_keep_asking_for_rows(self):
        for q in STAY_LIVE:
            with self.subTest(q):
                self.assertTrue(sweep_beats_kb(q), q)

    def test_the_environments_own_pre_checks_stay_live(self):
        for q in LIVE_PRECHECK:
            with self.subTest(q):
                self.assertFalse(wants_kb(q), q)


class LeftOpen(unittest.TestCase):
    def test_the_other_words_of_item_4_are_unchanged(self):
        for q in LEFT_OPEN:
            with self.subTest(q):
                self.assertFalse(wants_kb(q), q)
                self.assertTrue(sweep_beats_kb(q), q)


if __name__ == "__main__":
    unittest.main()
