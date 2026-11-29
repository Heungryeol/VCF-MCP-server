"""#514 (159, 2026-11-11): "VCF Operations 알림 정의 모범 사례" 가 이 환경의 알림 정의 목록 1,512개를 읽었다.

모범 사례는 문서가 답한다. Operations 문서 코퍼스(API_DOCS_DB)가 없는 서버에서는 "모범 사례" 가 문서 질문
낱말 어디에도 없어서, 문장 속 "알림 정의" 가 알림 정의 조회를 골랐다. 모델은 1,512개 목록을 받아
"모범 사례 문서는 결과에 없다 … 문서를 찾아보겠습니다" 로 끝냈다.
#514 (159): "VCF Operations 알림 정의 모범 사례" listed this environment's 1,512 alert definitions. Best
practices are documents; without the docs corpus the phrase was in no documentation word list, so "알림 정의"
picked the definitions listing and the model ended with "I will look for the documents".
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_fix1026 as F                     # noqa: E402  the lab-shaped fake
from test_smoke import topn_service          # noqa: E402  the Rightsizing fake
from product_mcp import paging               # noqa: E402

# 화면에서 물은 문장과 같은 뜻의 다른 말투(띄어쓰기·붙여쓰기·영어·다른 이름, QA 가 짚은 변형 포함).
# The reported sentence and the same question in other wordings (spacing, English, other names — QA variants).
BEST_PRACTICE = (
    "VCF Operations 알림 정의 모범 사례",
    "알림 정의 모범 사례",
    "알림 정의 모범사례 알려줘",
    "알림정의 모범 사례",
    "경보 정의 모범 사례",
    "Alert 정의 모범 사례",
    "Operations 알림 정의 베스트 프랙티스",
    "알림 정의 best practice",
    "VCF Operations 알림 정의 Best Practices",
    # "점검·대비·기준으로" 가 함께 있어도 문서 질문이다(넷째 QA).
    # Still document questions with 점검·대비·기준으로 in them (fourth QA).
    "알림 정의 점검 모범 사례",
    "DR 대비 알림 정의 모범 사례",
    "VCF Operations 알림 정의 모범 사례 기준으로 정리해줘",
    "알림 정의 모범 사례 대비표",
)


def ask(q, svc):
    paging.clear()
    return asyncio.run(svc.query(request=q, limit=20))


class TestBestPracticeIsADocumentQuestion514(unittest.TestCase):

    def test_an_alert_definition_best_practice_question_says_where_to_look_in_one_call(self):
        # 넘길 곳을 대지 않는다: vCenter 는 "알림 정의 모범 사례 보여줘" 를 ops_query 로 되돌려 제자리를 돌았다(QA).
        # No owner named: vCenter sent "알림 정의 모범 사례 보여줘" back to ops_query, a loop (QA).
        for q in BEST_PRACTICE + ("알림 정의 모범 사례 보여줘", "VCF Operations 알림 정의 모범 사례 보여줘"):
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertEqual(out.get("topic"), "best_practice", out)
                self.assertNotIn("owner", out)
                self.assertIn("Where to check", out["suggested_reply"])
                self.assertIn("do not call another tool", out["next_step"])

    def test_the_alert_definitions_are_not_read_for_a_best_practice_question(self):
        # 화면에서는 이 호출이 1,512개를 읽었다 — 답이 문서 쪽이면 이 환경을 읽을 까닭이 없다.
        # On the screen this call read 1,512 rows; a documentation answer has no reason to read this environment.
        fake = F.Fake()
        ask("VCF Operations 알림 정의 모범 사례", F.service(fake))
        self.assertFalse([p for _, p in fake.calls if "alertdefinition" in p.lower()], fake.calls)

    def test_alert_questions_without_a_best_practice_word_keep_their_route(self):
        # 이웃 문장: 알림 목록·심각한 알림·알림 정의 만드는 방법은 전과 같은 길이어야 한다.
        # Neighbours: alert lists, severity filters and the how-to keep the route they had.
        svc = F.service()
        for q in ("심각한 알림 보여줘", "esx08 알림 보여줘", "critical 알림 목록 보여줘"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, svc).get("topic"), "documentation")
        self.assertEqual(ask("VCF Operations 알림 정의 만드는 방법", svc).get("topic"), "documentation")

    def test_rightsizing_recommendations_are_still_this_environment(self):
        # "권장 사항" 은 넣지 않았다 — Operations UI 에서 Rightsizing 의 Recommendations 다(QA, 첫 안의 회귀).
        # "권장 사항" is not a best-practice word: in the Operations UI it is Rightsizing's Recommendations.
        dc = [{"id": "dc1", "name": "Mgmt01-dc01"}]
        rightsize = {"pageInfo": {"totalCount": 1, "page": 0, "pageSize": 100},
                     "reclaimRightsizeResources": [{"id": "c", "name": "0.PAIS-BASTION", "allocatedMemory": 16,
                                                    "allocatedCpu": 8, "reclaimableCpu": 4, "reclaimableMemory": 8.0}]}
        for q in ("Rightsizing 권장 사항 보여줘", "oversized VM 권장 사항 알려줘"):
            with self.subTest(q=q):
                svc = topn_service(dc, {"values": []}, optimization=rightsize)
                out = asyncio.run(svc.query(q))
                self.assertNotEqual(out.get("topic"), "documentation", out)
                self.assertTrue(any("rightsize/resources" in u for u in svc.client.urls), out)

    def test_a_compliance_question_is_not_handed_to_the_documents(self):
        # 위반·준수율은 Operations Compliance 의 질문이다 — 문서로 넘기면 vCenter 가 VM 전체 목록을 냈다(QA).
        # Violations and compliance scores belong to Operations Compliance; handed over, vCenter listed every VM.
        svc = F.service()
        # 위반을 다르게 말한 것도(위배·미충족·미흡·맞지 않는·따르지 않는·안 지킨·non-compliant·점수, 둘째 QA).
        # Violations in other words too (second QA).
        for q in ("best practice 위반 VM 보여줘", "보안 모범 사례 준수율", "모범 사례 위반 호스트 있어?",
                  "모범 사례에 맞지 않는 VM 보여줘", "best practice 를 따르지 않는 호스트", "best practice 미충족 호스트",
                  "모범 사례 미흡 호스트", "best practice 안 지킨 VM", "non-compliant best practice 호스트",
                  "모범 사례 위배 VM", "best practice score 낮은 클러스터",
                  "best practice violations 호스트", "모범 사례에 어긋난 VM", "모범 사례에서 벗어난 호스트",
                  "모범 사례 부적합 VM", "모범 사례 기준으로 클러스터 점검해줘", "best practice 대비 현재 설정 점검"):
            with self.subTest(q=q):
                self.assertNotIn(ask(q, svc).get("topic"), ("documentation", "best_practice"))

    def test_a_name_fragment_is_not_a_best_practice_question(self):
        # VM·템플릿 이름의 조각은 주제가 아니다 — 이름으로 대상을 찾는 길로 간다(셋째 QA).
        # A VM or template name fragment is not the topic; the name lookup runs (third QA).
        svc = F.service()
        for q in ("bestpractice-test VM 상태", "best-practice-web01 CPU 사용률"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, svc).get("topic"), "best_practice")

    def test_the_reply_does_not_claim_documents_were_not_searched(self):
        # 코퍼스를 켠 서버에서도 같은 문구가 나가므로 "검색하지 않는다" 고 말하지 않는다(셋째 QA).
        # The same text follows a corpus search that found nothing, so it must not say nothing was searched.
        reply = ask("VCF Operations 알림 정의 모범 사례", F.service())["suggested_reply"]
        self.assertNotIn("검색하지 않", reply)
        self.assertNotIn("docs.vmware.com", reply)

    def test_an_encryption_best_practice_is_not_read_as_password_accounts(self):
        # 코퍼스가 없으면 "암호화" 의 "암호" 가 비밀번호 관리 조회를 골라 "만료 임박 계정 0개" 를 냈다.
        # Without the corpus, "암호" inside "암호화" picked password management: "0 accounts about to expire".
        out = ask("vSAN 암호화 베스트 프랙티스 알려줘", F.service())
        self.assertEqual(out.get("topic"), "best_practice", out)
        self.assertNotIn("password_management", str(out.get("used", "")))


class TestWithTheCorpusTheCorpusStillAnswers514(unittest.TestCase):
    """코퍼스가 켜진 서버에서는 모범 사례 질문을 넘기지 않고 코퍼스에서 찾는다(전과 같다).
    With the corpus on, a best-practice question is still searched there, not handed over (as before)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "corpus.sqlite")
        db = sqlite3.connect(self.path)
        db.executescript(
            "CREATE TABLE doc(id TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, status TEXT);"
            "CREATE TABLE section(id INTEGER PRIMARY KEY, doc_id TEXT, seq INTEGER, heading TEXT, text TEXT);"
            "CREATE VIRTUAL TABLE fts USING fts5(title, heading, text, tokenize='porter unicode61');")
        text = ("When Data-in-Transit Encryption is enabled, all hosts that join a vSAN cluster are "
                "authenticated with dynamically generated symmetric keys (rotated daily by default).")
        db.execute("INSERT INTO doc VALUES (?,?,?,?,?)",
                   ("url:enc", "urls", "", "vSAN Encryption Services", "ok"))
        db.execute("INSERT INTO section VALUES (?,?,?,?,?)", (1, "url:enc", 0, "p.1 > p.20", text))
        db.execute("INSERT INTO fts(rowid, title, heading, text) VALUES (?,?,?,?)",
                   (1, "vSAN Encryption Services", "p.1 > p.20", text))
        db.commit()
        db.close()
        self.svc = F.service()
        self.svc.config.docs_db = self.path

    def tearDown(self):
        self.dir.cleanup()

    def test_a_best_practice_question_is_answered_from_the_corpus(self):
        for q in ("vSAN 암호화 베스트 프랙티스 알려줘", "vSAN 암호화 모범사례"):
            with self.subTest(q=q):
                out = ask(q, self.svc)
                self.assertEqual(out.get("used", {}).get("op_id"), "docs_search", out)


class TestAdminQaFixes522(unittest.TestCase):
    """관리자 QA #522 의 1차 수정 / first-pass fixes for the admin's QA on #522."""

    # F1: 이 환경이 모범 사례에 맞는지 묻는 문장 -- main 에서 데이터를 내던 문장이 "확인할 곳" 으로 빠졌다.
    # Sentences asking whether this environment follows the practice: main answered them with data.
    ABOUT_THIS_ENVIRONMENT = (
        "HA 설정 best practice 맞아?",
        "우리 환경 HA admission control 설정 모범 사례대로야?",
        "ks-mgmt-cl01 HA 설정 모범 사례대로 되어 있어?",
        "NSX Manager 백업 모범 사례대로 되고 있어?",
        "클러스터 용량 남은 기간 모범 사례 기준으로 괜찮아?",
        "ks-vcs9-mgmt.rainbow.lab 이 YELLOW 인 이유 best practice 관점에서",
        "esx08 알림 best practice 대로 설정됐어?",
    )

    def test_a_sentence_about_this_environment_keeps_its_data_route(self):
        svc = F.service()
        for q in self.ABOUT_THIS_ENVIRONMENT:
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, svc).get("topic"), "best_practice")

    def test_a_product_or_version_word_is_no_object_name(self):
        # vcf9·vsphere8 은 이름이 아니다 -- 문서 질문 그대로 / product and version words keep the document answer
        svc = F.service()
        for q in ("VCF9 알림 정의 모범 사례", "VCF 9.1 알림 정의 모범 사례", "vSphere8 모범 사례"):
            with self.subTest(q=q):
                self.assertEqual(ask(q, svc).get("topic"), "best_practice")

    def test_other_wordings_of_the_same_question_do_not_read_the_definitions(self):
        # F2: "알림 정의 권장 구성 알려줘" 가 알림 정의 1,512개를 읽었다 / the 1,512 definitions were read
        for q in ("알림 정의 권장 구성 알려줘", "알림 정의 작성 요령 알려줘", "알림 정의 설계 원칙 알려줘",
                  "alert definition guidelines"):
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertEqual(out.get("topic"), "best_practice", out)
                self.assertFalse([p for _, p in fake.calls if "alertdefinition" in p.lower()], fake.calls)

    def test_the_pointer_names_the_document_and_the_products_chapter(self):
        # F3: 알림 정의 문서 제목, 그리고 Operations 장으로 못 박지 않는다 / the title, and not always the Operations chapter
        reply = ask("VCF Operations 알림 정의 모범 사례", F.service())["suggested_reply"]
        self.assertIn("Alert Definition Best Practices", reply)
        self.assertIn("해당 제품 장", reply)


class TestBReview523(unittest.TestCase):
    """B 리뷰 #523 / B's review of the admin's first-pass fixes."""

    RIGHTSIZE = {"pageInfo": {"totalCount": 1, "page": 0, "pageSize": 100},
                 "reclaimRightsizeResources": [{"id": "c", "name": "0.PAIS-BASTION", "allocatedMemory": 16,
                                                "allocatedCpu": 8, "reclaimableCpu": 4, "reclaimableMemory": 8.0}]}

    def test_a_rightsizing_recommended_configuration_still_reads_rightsizing(self):
        # 맨 "권장 구성" 은 Rightsizing 의 권장 크기다 / a bare "권장 구성" is Rightsizing's recommended size
        for q in ("oversized VM 권장 구성 보여줘", "Rightsizing 권장 구성 보여줘", "undersized VM 권장 구성 보여줘"):
            with self.subTest(q=q):
                svc = topn_service([{"id": "dc1", "name": "Mgmt01-dc01"}], {"values": []}, optimization=self.RIGHTSIZE)
                out = asyncio.run(svc.query(q))
                self.assertNotEqual(out.get("topic"), "best_practice", out)
                self.assertTrue(any("rightsize/resources" in u for u in svc.client.urls), out)

    def test_an_alert_definition_recommended_configuration_is_still_best_practice(self):
        for q in ("알림 정의 권장 구성 알려줘", "알림정의 권장 구성"):
            with self.subTest(q=q):
                self.assertEqual(ask(q, F.service()).get("topic"), "best_practice")

    def test_geudaero_is_not_an_ending_about_this_environment(self):
        # "그대로" 에는 "대로" 가 들어 있다 / "그대로" contains "대로"
        fake = F.Fake()
        out = ask("알림 정의 모범 사례 그대로 알려줘", F.service(fake))
        self.assertEqual(out.get("topic"), "best_practice", out)
        self.assertFalse([p for _, p in fake.calls if "alertdefinition" in p.lower()], fake.calls)

    def test_standard_and_level_words_are_no_object_name(self):
        for q in ("vSAN ESA RAID5 모범 사례", "TLS1.2 인증서 모범 사례", "AES256 암호화 모범 사례"):
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertEqual(out.get("topic"), "best_practice", out)
                self.assertEqual(fake.calls, [])

    def test_a_sentence_that_picks_this_environments_data_is_not_a_dead_end(self):
        # 관리자 QA #522 가 남긴 두 문장 / the two sentences the admin's QA left
        for q in ("30일 이내 만료 인증서 모범 사례 기준으로 있어?", "가장 시급한 개선 항목 best practice 기준으로 알려줘"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, F.service()).get("topic"), "best_practice")

    def test_document_questions_about_expiry_priority_and_definitions_stay_best_practice(self):
        # QA: 맨 "만료·우선순위" 를 unless 에 넣었더니 문서 질문이 이 환경 표로 갔다 / bare words sent these to data
        for q in ("알림 우선순위 정의 모범 사례", "alert priority best practices", "인증서 만료 관리 모범 사례",
                  "certificate expiration best practice", "비밀번호 만료 정책 모범 사례", "용량 관리 개선 항목 모범 사례",
                  "알림 정의의 권장 구성 알려줘", "alert definition 권장 구성", "알림 정의에 대한 권장 구성 알려줘",
                  "alert definitions 권장 구성", "알림 권장 구성 알려줘", "알림에 대한 권장 구성",
                  "alert 의 권장 구성", "경보에 관한 권장 구성", "알림에 대해서 권장 구성", "만료된 인증서 교체 모범 사례",
                  "만료되는 비밀번호 관리 모범 사례", "CPU 과다 할당 모범 사례", "Rightsizing 모범 사례",
                  "최대로 성능 내는 vSAN 모범 사례",
                  "SHA-256 인증서 모범 사례", "AES-256 암호화 모범 사례"):
            with self.subTest(q=q):
                fake = F.Fake()
                out = ask(q, F.service(fake))
                self.assertEqual(out.get("topic"), "best_practice", out)
                self.assertEqual(fake.calls, [])

    def test_other_wordings_followed_by_daero_ask_about_this_environment(self):
        # QA: "guideline대로야?" 는 이 환경을 묻는다 / asks about this environment
        for q in ("HA 설정 guideline대로야?", "HA 설계 원칙대로야?", "HA 설정 모범 사례 기준대로야?",
                  "HA 설정 best practice에 나온 대로야?", "HA 설정 best practice 권장대로야?",
                  "HA 설정 모범 사례 그대로야?", "NSX 백업 설정 best practice 그대로야?"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, F.service()).get("topic"), "best_practice")

    def test_a_short_hyphenated_host_name_is_still_an_object(self):
        # QA: 하이픈을 모든 접두어에 허용하면 esxi-01·nsx-01 이 이름이 아니게 됐다 / hosts stay names
        for q in ("esxi-01 HA 설정 best practice", "nsx-01 백업 모범 사례", "raid5-vm01 모범 사례", "t-01 모범 사례"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, F.service()).get("topic"), "best_practice")

    def test_a_product_word_with_a_leading_zero_is_a_host_name(self):
        # #658 O-01 (A review on #522): esxi01·nsx01·vcf01 were swallowed as product words
        for q in ("esxi01 HA 모범 사례 알려줘", "nsx01 백업 모범 사례 알려줘", "vcf01 모범 사례", "vsan01 모범 사례",
                  "esx01 HA 모범 사례 알려줘"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, F.service()).get("topic"), "best_practice")
        # The product's own versions stay product words: still the document answer.
        for q in ("esxi8 모범 사례", "nsx4 백업 모범 사례", "vcf9.1 모범 사례", "VSAN8 모범 사례", "vsphere80 모범 사례"):
            with self.subTest(q=q):
                self.assertEqual(ask(q, F.service()).get("topic"), "best_practice")

    def test_a_vm_with_alerts_and_a_recommended_configuration_is_not_best_practice(self):
        # 넷째 QA: 알림 뒤 빈칸에 대상 구절이 들어갔다 / an object phrase sat in the gap after "알림"
        for q in ("알림 있는 VM 권장 구성", "알림 뜬 VM 권장 구성 보여줘", "경보 있는 VM 권장 구성"):
            with self.subTest(q=q):
                self.assertNotEqual(ask(q, F.service()).get("topic"), "best_practice")


if __name__ == "__main__":
    unittest.main()
