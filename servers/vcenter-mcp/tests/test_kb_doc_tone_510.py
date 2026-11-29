"""#510 (159, 2026-11-11): two documents-have-it questions that ended as "다룰 수 없다" or as an API call.

    라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?  -> no_match                         (KB 443240)
    VCF 9.0 다운로드 어디서 받아?                         -> no_match / get_api_..._load_balancers (KB 401497)

The first fix here (a document search after "no API found") worked only against the test spec of fourteen operations. The
deployed vcenter.yaml has 1,354, where the words of the sentence always find some operation and the sentence never reaches the
"no API found" exit. The tone is the signal, so it is read in `wants_kb` ahead of the live words: what a thing's trouble does
to another ("무슨 영향"), where to get it ("어디서 받", "다운로드 링크"), what a label means ("의미", "뜻"). Not with a word for
rows or now, a name, or a kind of object of this environment.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_doc_tone_510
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

from vcenter_mcp import kb as kbmod                      # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, wants_kb       # noqa: E402


class TestTheTwoSentencesAndTheirNeighbours(unittest.TestCase):
    def test_each_goes_to_the_documents(self):
        for sentence in ("라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?", "VCF 9.0 다운로드 어디서 받아?",
                         "vSphere 9.0 은 어디서 받아", "VCF 9.0 다운로드 링크 알려줘", "VCF 9.0 다운로드 위치",
                         "Arista 7050 LED 뜻 알려줘", "vCenter 에서 라이선스 서버 다운 시 영향 보여줘",
                         "라이선스 서버가 내려가면 어떤 영향이 있나요", "Arista 7050 상태 LED 의미", "ESXi 9.0 ISO 받는 곳"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))


class TestWhatStaysOnTheLiveRoute(unittest.TestCase):
    def test_rows_now_names_and_objects_of_this_environment(self):
        for sentence in ("영향 받는 VM 목록", "영향 받는 호스트 몇 대야", "esx08 에 영향 있는 알람", "ks-vro 에 영향이 있어?",
                         "현재 영향 받는 서비스", "지금 어디서 받아", "우리 라이선스 서버 지금 살아 있어?", "현재 상태 의미",
                         "VM 에 영향을 받는 호스트 목록", "최근 다운로드 이력"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))

    def test_the_sentences_the_first_attempt_took_from_the_live_route(self):
        # admin QA of #515: the document fallback answered these with a page; none has the tone, so nothing here moves them
        for sentence in ("Edge 노드 상태", "vCenter 몇 버전이야?", "HA 설정 어떻게 돼 있어?", "what can you do", "유지보수", "연결상태",
                         "T1 게이트웨이 라우팅 테이블"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))

    def test_an_alert_is_the_alert_rungs(self):
        # #436: "Load Balancer 서비스 상태 알람 뜻이 뭐야" is Operations' / NSX's; what an alert means is alert_symptom's
        for sentence in ("Load Balancer 서비스 상태 알람 뜻이 뭐야", "NSX 서비스 상태 경보 의미", "이 알람은 어떤 영향이 있어?"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))

    def test_a_question_asked_of_the_agent_itself(self):
        self.assertFalse(wants_kb("너의 영향력은 어디서 받아?"))


PAGES = {
    "kb-401497.html": ("<html><head><title>VMware VCF 9.0 or VVF 9.0 downloads in the Broadcom Support Portal</title></head>"
                       "<body><h2>Resolution</h2><p>Download the VCF 9.0 binaries from the Broadcom Support Portal: sign in, "
                       "open My Downloads and choose VMware Cloud Foundation.</p></body></html>"),
    "kb-500001.html": ("<html><head><title>VCF Download Tool 9.1.0.0400 Release Notes</title></head>"
                       "<body><h2>Release Notes</h2><p>The VCF Download Tool downloads VCF binaries. " + "Download the tool. " * 11 +
                       "</p></body></html>"),
}


def _kb_dir():
    root = tempfile.mkdtemp()
    files = dict(PAGES)
    for n in range(120):
        files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore capacity note {n}</title></head><body><h2>Resolution</h2>"
                                      f"<p>Review datastore {n} capacity and check the cluster status.</p></body></html>")
    with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return root


class TestTheReleaseNotesOfATool(unittest.TestCase):
    """"VCF 9.0 다운로드 어디서 받아?" -- the release notes of the download TOOL scored 33.3 against the portal article's 31.3;
    where to get the product is the article's."""

    def setUp(self):
        self.dir = _kb_dir()
        self.kb = KnowledgeBase(self.dir, min_score=4.0).load()
        self.assertTrue(self.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def first(self, sentence):
        return self.kb.search(sentence, limit=10)[0][0].kb_id

    def test_where_to_get_it_is_the_portal_article(self):
        for sentence in ("VCF 9.0 다운로드 어디서 받아?", "VCF 9.0 다운로드 링크 알려줘"):
            with self.subTest(sentence):
                self.assertEqual(self.first(sentence), "kb-401497")

    def test_the_notes_still_answer_when_the_tool_is_asked_about(self):
        self.assertEqual(self.first("VCF Download Tool 릴리스 노트 download"), "kb-500001")

    def test_the_demotion_is_the_whole_difference(self):
        saved = kbmod.RERANK["notes_for_where"]
        kbmod.RERANK["notes_for_where"] = 1.0
        try:
            self.assertEqual(self.first("VCF 9.0 다운로드 어디서 받아?"), "kb-500001")
        finally:
            kbmod.RERANK["notes_for_where"] = saved



class TestTheThreeGuards(unittest.TestCase):
    """#515 admin QA (deployed vcenter.yaml, 1,354 operations): the tone alone took this environment's questions to unrelated
    pages -- an impact asked about now (KB 344928, KB 345227), "백업 받는 곳" (p.4262 instead of the backup job), and an
    object's state with 의미 ("세그먼트 상태 의미" -> "NSX Edge bridge state is down", "클러스터 상태 노란색 뜻" -> Arista p.30)."""

    def test_an_impact_is_a_document_only_when_it_asks_what_would_happen(self):
        for sentence in ("라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?", "vCenter 에서 라이선스 서버 다운 시 영향 보여줘",
                         "라이선스 서버 끊기면 vCenter 영향 있어?", "vMotion MTU 9000 으로 바꾸면 어떤 영향이 있어?"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("이번 장애 영향 알려줘", "이 장애가 어떤 영향을 주고 있어?", "이 문제 영향이 있어?", "이 이슈 영향 있어?",
                         "영향 받는 서비스 있어?", "장애 영향 받은 서비스 알려줘", "vMotion 네트워크 MTU 변경 영향 알려줘",
                         "T1 게이트웨이 내려가면 어떤 세그먼트가 영향 받아?", "영향 받는 세그먼트 있어?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))

    def test_where_backups_are_taken_is_not_a_download(self):
        for sentence in ("vCenter 백업 받는 곳 어디로 설정돼 있어?", "백업 받는 경로 보여줘", "vCenter 백업 파일 받는 위치", "백업 어디서 받아?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("VCF 9.0 다운로드 어디서 받아?", "VMware Tools 어디서 받아?", "vCenter 루트 CA 인증서 다운로드 위치"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))

    def test_an_objects_state_is_not_a_labels_meaning(self):
        for sentence in ("세그먼트 상태 의미", "트랜스포트 노드 상태 의미", "라이선스 상태 의미", "T1 상태 의미", "이 VM 상태 의미",
                         "데이터스토어 상태 회색 의미", "클러스터 상태 노란색 뜻", "Tools 상태 의미", "vCenter HA 상태 의미"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("Arista 7050 상태 LED 의미", "Arista 7050 상태 표시등 의미", "Arista 7050 LED 뜻 알려줘"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))


class TestTheSameQuestionInOtherWords(unittest.TestCase):
    """#515 admin QA F6: "어디서" = "어디에서", "다운로드는 어디서 해?" asks where to download, "무슨 의미야" asks what it means --
    they went to API operations (foundation_load_balancers, deployment_size_status) while the shorter wording went to the document."""

    def test_where_to_download_in_other_words(self):
        for sentence in ("VCF 9.0 은 어디에서 다운로드해?", "VCF 9.0 다운로드는 어디서 해?", "vSphere 9.0 어디에서 받아?", "ESXi 9.0 다운로드는 어디서 해야 해?"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("백업 어디서 받아?", "esx08 어디에서 받아?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))

    def test_what_a_label_means_in_other_words(self):
        self.assertTrue(kbmod.asks_a_document_tone_510("Arista 7050 상태 LED 가 무슨 의미야?"))
        for sentence in ("세그먼트 상태가 무슨 의미야?", "T0 상태 무슨 의미야", "이 알림 무슨 뜻이야"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))



class TestTheGuardsSecondPass(unittest.TestCase):
    """#515 admin QA, second pass: the object list of the state guard was Korean-only and vCenter-only, it did not read a
    pointed-at object with words between, and "어디서 받아" also took where a setting is received from."""

    def test_an_objects_state_in_english_or_nsx_words_or_pointed_at(self):
        for sentence in ("T0 업링크 상태 의미", "Cluster 상태 의미", "host 상태 의미", "datastore1 상태 의미", "datastore1 상태 무슨 의미야?",
                         "BGP 이웃 상태 의미", "BGP 이웃 상태가 무슨 의미야?", "로드밸런서 상태 의미", "그 호스트 연결 상태 의미가 뭐야",
                         "이 VM 전원 상태 의미"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("Arista 7050 상태 LED 의미", "Arista 7050 상태 LED 가 무슨 의미야?", "VM 전원 상태 의미"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))

    def test_where_a_setting_is_received_from_is_not_a_download(self):
        for sentence in ("NTP 시간은 어디서 받아?", "vCenter 는 시간을 어디에서 받아?", "DNS 는 어디서 받아?", "T0 는 경로를 어디서 받아?",
                         "세그먼트는 IP 를 어디에서 받아?", "IP 풀 어디서 받아?", "Edge 는 라우팅을 어디서 받아?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("VCF 9.0 다운로드 어디서 받아?", "VCF 9.0 은 어디에서 다운로드해?", "VMware Tools 어디서 받아?", "vSphere 9.0 은 어디서 받아"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))

    def test_a_vmkernel_or_nic_name_is_a_name_of_this_environment(self):
        for sentence in ("vmk1 MTU 바꾸면 영향 있어?", "vmnic2 가 끊기면 어떤 영향이 있어?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        # a word that only looks like one ("vmk" alone, "vmkernel") is not a name
        for sentence in ("vMotion MTU 9000 으로 바꾸면 어떤 영향이 있어?", "VMkernel 어댑터 MTU 를 바꾸면 어떤 영향이 있어?"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))


class TestTheGuardsThirdPass(unittest.TestCase):
    """#515 admin re-QA (0b9a74e): one more noun after the setting ("NTP 서버를") and the other words for the same rows ("BGP 피어",
    "VDS", "스냅샷") slipped past the two guards and went to unrelated pages."""

    def test_a_setting_with_one_more_noun_is_still_where_it_is_received_from(self):
        for sentence in ("vCenter 는 NTP 서버를 어디서 받아?", "NTP 서버는 어디서 받아?", "DNS 서버는 어디서 받아?",
                         "ESXi 는 DNS 설정을 어디서 받아?", "NSX Manager 는 NTP 서버를 어디서 받아?", "시간 동기화는 어디서 받아?"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        for sentence in ("VMware Tools 어디서 받아?", "VCF 9.0 다운로드 어디서 받아?", "NTP 서버 설치 파일 다운로드 어디서 받아?"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))

    def test_the_other_words_for_the_same_rows(self):
        for sentence in ("BGP 피어 상태 의미", "BGP 피어 상태가 무슨 의미야?", "BGP 세션 상태 의미", "BGP peer 상태 의미",
                         "포트그룹 상태 의미", "VDS 상태 의미", "분산 스위치 상태 의미", "스냅샷 상태 의미"):
            with self.subTest(sentence):
                self.assertFalse(kbmod.asks_a_document_tone_510(sentence))
        # No table takes these: the right page stays the answer ("VPN 세션 상태 down 의미" -> p.3394).
        for sentence in ("VPN 세션 상태 down 의미", "vSAN 디스크 상태 의미", "TEP 상태 의미"):
            with self.subTest(sentence):
                self.assertTrue(kbmod.asks_a_document_tone_510(sentence))


if __name__ == "__main__":
    unittest.main()
