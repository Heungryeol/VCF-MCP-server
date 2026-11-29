"""#320: a Korean word whose letters merely sit inside another word must not search for its own English.

`expand_kb_terms` matched every key as a substring, so "중복제거" (deduplication) also asked for "복제"
(replication) and "제거" (remove), "스위치" (switch) for "위치" (location), "잠금 해제" (unlock) for "해제"
(unregister, remove), "데이터 축소" for "축소" (shrink). 159 11-05, measured against the loaded KB:
"중복제거를 disable 하는 방법" and "데이터 축소 기능 설명해줘" opened the page that removes a host from a cluster,
"스위치 MTU 확인" opened Configure Global Gateway Settings. The fix is a short list, not a guard over
every key pair: of the 97 pairs where one key sits inside another, 56 share an English word (the longer key
already says it) and most of the rest are the same word in a longer form, where dropping the short key loses the
word the documents use ("서버 부팅이 안 돼요" found nothing). Each entry here was measured on both KBs.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K                                  # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, expand_kb_terms        # noqa: E402


def has(sentence, *tokens):
    got = set(expand_kb_terms(sentence))
    return all(t in got for t in tokens)


def lacks(sentence, *tokens):
    got = set(expand_kb_terms(sentence))
    return not any(t in got for t in tokens)


class TestTheLongerWordUsesUpItsLetters(unittest.TestCase):
    def test_dedup_is_not_replication_plus_removal(self):
        for q in ("중복제거를 disable 하는 방법", "중복 제거를 disable 하는 방법", "중복제거 기능 설명해줘"):
            self.assertTrue(has(q, "deduplication", "dedup"), q)
            self.assertTrue(lacks(q, "remove", "removal", "decommission", "replication", "replicate"), q)

    def test_data_reduction_is_not_shrink(self):
        for q in ("데이터 축소 기능 설명해줘", "vSAN 데이터축소 설정 방법"):
            self.assertTrue(has(q, "efficiency", "reduction"), q)
            self.assertTrue(lacks(q, "shrink"), q)

    def test_a_switch_is_not_a_location(self):
        self.assertTrue(has("스위치 MTU 확인", "switch"))
        self.assertTrue(lacks("스위치 MTU 확인", "location"))
        self.assertTrue(lacks("스위치 포트 설정 방법", "location"))

    def test_unlock_is_not_unregister(self):
        for q in ("계정 잠금 해제 방법", "root 계정 잠금해제"):
            self.assertTrue(has(q, "unlock"), q)
            self.assertTrue(lacks(q, "unregister", "remove"), q)

    def test_a_template_is_not_a_fleet(self):
        self.assertTrue(has("VM 템플릿 만드는 방법", "template"))
        self.assertTrue(lacks("VM 템플릿 만드는 방법", "fleet"))

    def test_end_of_support_is_not_shutdown(self):
        for q in ("ESXi 7.0 지원 종료 일정", "지원종료 후 업그레이드 방법"):
            self.assertTrue(has(q, "end", "support"), q)
            self.assertTrue(lacks(q, "shutdown", "shutting", "stop"), q)


class TestTheShortWordStillSpeaksOutsideThem(unittest.TestCase):
    def test_the_same_words_alone_or_beside_another_word_keep_their_english(self):
        for q, token in (("VM 복제 방법", "replication"), ("호스트 제거 방법", "remove"),
                         ("클러스터 축소 방법", "shrink"), ("VM 등록 해제 방법", "unregister"),
                         ("호스트 종료 방법", "shutdown"), ("스위치 위치 확인 방법", "location"),
                         ("플릿 매니저 설치", "fleet")):
            self.assertTrue(has(q, token), (q, token))

    def test_the_two_words_in_one_sentence_each_keep_their_own(self):
        # "스위치" uses up its 위치, the separate "위치" still counts; likewise "복제" beside "중복제거".
        self.assertTrue(has("스위치 위치 확인", "switch", "location"))
        self.assertTrue(has("중복제거 설정을 VM 복제 후 확인", "dedup", "replication"))

    def test_the_pairs_that_are_one_word_in_a_longer_form_are_left_alone(self):
        # Dropping the short word there loses the word the documents use: no guard over every pair.
        for q, token in (("서버 부팅이 안 돼요", "boot"), ("서버를 랙에 설치하는 방법", "install"),
                         ("호스트 연결 끊김 해결", "disconnect"), ("네트워크 카드 교체 방법", "network"),
                         ("인증서 만료전 알림", "expired"), ("전원 공급 장치 교체", "power"),
                         ("로그인 오류 해결", "log"), ("vCenter 서비스 재시작", "start"),
                         ("vSAN 장애조치 방법", "failure"), ("모니터링 설정 방법", "video")):
            self.assertTrue(has(q, token), (q, token))


class TestTheList(unittest.TestCase):
    def test_each_entry_is_a_key_inside_a_longer_key(self):
        for short, longers in K._LETTERS_INSIDE.items():
            self.assertIn(short, K.KB_TERMS, short)
            for longer in longers:
                self.assertIn(short, longer, (short, longer))
                self.assertIn(longer, K.KB_TERMS, longer)        # the longer word says what it means

    def test_the_list_is_the_measured_one(self):
        # Adding a pair means measuring it on both KBs first (the comment above the list says how); this pins
        # the list so a new entry shows in review.
        self.assertEqual(
            {k: tuple(v) for k, v in K._LETTERS_INSIDE.items()},
            {"위치": ("스위치",), "플릿": ("템플릿",), "해제": ("잠금 해제", "잠금해제"),
             "복제": ("중복제거",), "제거": ("중복제거", "중복 제거"), "축소": ("데이터 축소", "데이터축소"),
             "종료": ("지원 종료", "지원종료", "강제 종료", "강제종료"), "포트": ("트랜스포트",),
             "강제": ("강제로 끄", "강제 종료", "강제종료"), "강제로": ("강제로 끄",),
             "설정": ("트랜스포트 존 설정", "트랜스포트존 설정"),
             # (#653) measured on both KBs: without these "NVDS 업그레이드 방법" took the vSphere Distributed Switch page
             "vds 업그레이드": ("n-vds 업그레이드", "nvds 업그레이드"), "vds 버전": ("n-vds 버전", "nvds 버전")})

    def test_the_opposites_table_is_not_widened(self):
        self.assertEqual(sorted(K._REVERSED_BY), ["커미션", "활성화"])


DOCS = {
    "vcf-shrink.md": ("# Remove a Host from a vSphere Cluster in a Workload Domain\n\n## Remove a host\n"
                      "Remove the host from the cluster, then remove the host and decommission it. Removal of a host "
                      "shrinks the workload domain; replication of the host profile is not needed.\n"),
    "vsan-dedup.md": ("# Disable Deduplication and Compression on vSAN Cluster\n\n## Disable deduplication\n"
                      "Disable deduplication and compression on the vSAN cluster from the vSphere Client; "
                      "deduplication and compression are disabled for every disk group.\n"),
    "gateway.md": ("# Gateway Location\n\n## Location\nThe location of the gateway and the location MTU. "
                   "The location applies to the whole location group; each location keeps its own MTU.\n"),
    "vds-mtu.md": ("# Configure the MTU of a vSphere Distributed Switch\n\n## MTU\nSet the MTU of the distributed "
                   "switch to 9000 in the vSphere Client and apply it to the switch uplinks.\n"),
}


class TestTheRankingOnASmallKb(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "kb-public.tar"), "w") as tar:
            for name, text in DOCS.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def top(self, q):
        hits = self.kb.search(q, limit=3)
        return hits[0][0].kb_id if hits else ""

    def test_dedup_questions_open_the_dedup_page_not_the_remove_a_host_page(self):
        for q in ("중복제거를 disable 하는 방법", "중복 제거를 disable 하는 방법"):
            self.assertIn("dedup", self.top(q), q)

    def test_a_distributed_switch_question_opens_the_switch_page_not_the_location_one(self):
        self.assertIn("vds-mtu", self.top("스위치 MTU 확인"))


class TestThePhraseListIsNotGuarded(unittest.TestCase):
    """The asymmetry the comment in phrases_in() states (#326): phrases_in() is not behind _LETTERS_INSIDE."""

    def test_the_token_list_drops_the_short_word_inside_the_long_one(self):
        self.assertNotIn("decommission", K.expand_kb_terms("중복제거 방법"))

    def test_the_phrase_list_still_carries_its_expansion_string(self):
        self.assertIn("remove removal decommission undeploy", K.phrases_in("중복제거 방법"))


if __name__ == "__main__":
    unittest.main()
