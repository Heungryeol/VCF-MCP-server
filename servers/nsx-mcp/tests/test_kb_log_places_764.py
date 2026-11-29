"""Issue #764 K-61: "where is the log of <component>" answered from the operations note's own tables.

  "hostd 로그 위치", "vpxd 로그 경로", "NSX Manager 로그 어디", "vmkernel 로그 위치" went to the search, which opened
  whatever page the word matched. The operations note (opsnote-log-file-locations) already lists the files by product; the
  dictionary is read from its tables when the knowledge base loads (no second copy to keep in step), and a question that names
  a component opens the row of that component -- every product's row when more than one has it (vmkernel: ESXi and the NSX
  transport node). A product named alone ("vCenter 로그 위치") stays the search's: the admin's #782 decision.

  Not this: a fault beside the word ("NSX Edge 배포 실패 로그 위치" is the deploy article's question), a how-to ("hostd 로그
  수집 방법"), a host or VM named for its own log ("esx08 로그 보여줘"), and any knowledge base that does not hold the note.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_log_places_764
"""
from __future__ import annotations

import io
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.kb import KnowledgeBase, asks_log_place, parse_log_places   # noqa: E402

NOTE = """# 로그 파일 위치 — ESXi · vCenter · NSX

## ESXi 호스트 로그 위치 (p.1)

ESXi 호스트의 로그는 `/var/log/` 아래에 있다.

| 파일 | 내용 |
|---|---|
| /var/log/vmkernel.log | VMkernel 핵심 로그 — 드라이버, PSOD 직전 메시지 |
| /var/log/hostd.log | 호스트 관리 에이전트(hostd) — VM 전원·구성 작업 |
| /var/log/vpxa.log | vCenter 에이전트(vpxa) — vCenter 가 호스트에 지시한 작업 |
| /var/log/syslog.log | 관리 서비스 일반 로그 |

## vCenter Server (VCSA) 로그 위치 (p.2)

지원 번들: `vc-support`.

| 파일 | 내용 |
|---|---|
| /var/log/vmware/vpxd/vpxd.log | vCenter 핵심 서비스(vpxd) |
| /var/log/vmware/vsphere-ui/logs/ | vSphere Client(vsphere-ui) |
| /var/log/vmware/sso/ | 인증 서비스(SSO, STS) |

## NSX 로그 위치 (p.3)

NSX 의 지원 번들은 `get support-bundle`.

| 구성 요소 | 파일 |
|---|---|
| NSX Manager | /var/log/syslog, /var/log/proton/nsxapi.log (API·정책 실현) |
| NSX Edge | /var/log/syslog, /var/log/frr/frr.log |
| ESXi 트랜스포트 노드 | /var/log/nsx-syslog.log (NSX 커널 모듈), /var/log/vmkernel.log (오버레이 터널) |
"""

EXTRA_ROW = "| NSX Edge 게이트웨이 | /var/log/envoy/envoy.log (envoy 프록시) |\n"

HERE = os.path.dirname(os.path.abspath(__file__))
REAL = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "nsx"))


def _kb(note: str = NOTE, name: str = "opsnote-log-file-locations") -> tuple:
    tmp = tempfile.TemporaryDirectory()
    data = note.encode("utf-8")
    with tarfile.open(os.path.join(tmp.name, "opsnote-test.tar.gz"), "w:gz") as tar:
        info = tarfile.TarInfo(name + ".md")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return tmp, KnowledgeBase(source=tmp.name).load()


class TestLogPlaces(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.kb = _kb()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rows(self, q):
        out = self.kb.log_places(q)
        self.assertIsNotNone(out, q)
        return out

    def test_single_product_rows(self):
        for q, path, other in (("hostd 로그 위치", "/var/log/hostd.log", "/var/log/vpxa.log"),
                               ("vpxa 로그 경로 알려줘", "/var/log/vpxa.log", "/var/log/hostd.log"),
                               ("vpxd 로그 어디에 있어?", "/var/log/vmware/vpxd/vpxd.log", "vsphere-ui"),
                               ("vsphere ui 로그 위치", "vsphere-ui", "vpxd.log"),
                               ("sso 로그 위치", "/var/log/vmware/sso/", "vpxd.log"),
                               ("NSX Manager 로그 어디야", "/var/log/proton/nsxapi.log", "frr.log"),
                               ("hostd.log 어디야", "/var/log/hostd.log", "/var/log/vpxa.log")):
            with self.subTest(q=q):
                out = self.rows(q)
                self.assertIn(path, out["reply"])
                self.assertNotIn(other, out["reply"])
                self.assertEqual(out["used"]["matched_by"], "log-component")
                self.assertIn("opsnote-log-file-locations", out["reply"])
                self.assertEqual(out["source"], "kb")

    def test_a_component_in_two_products_shows_both_rows(self):
        out = self.rows("vmkernel 로그 위치")
        self.assertEqual(len(out["used"]["products"]), 2)
        self.assertIn("/var/log/vmkernel.log | VMkernel", out["reply"])
        self.assertIn("ESXi 트랜스포트 노드", out["reply"])
        out = self.rows("syslog 로그 위치")
        self.assertEqual(len(out["used"]["products"]), 2)
        self.assertIn("NSX Manager", out["reply"])
        self.assertIn("NSX Edge", out["reply"])

    def test_the_nsx_word_in_a_description_is_not_a_name(self):
        # "(NSX 커널 모듈)" sits in the transport node's row; "NSX Manager" must not open it.
        out = self.rows("NSX Manager 로그 어디")
        self.assertNotIn("트랜스포트 노드", out["reply"])
        self.assertNotIn("frr.log", out["reply"])

    def test_the_part_of_a_component_name_in_korean(self):
        self.assertIn("nsx-syslog.log", self.rows("트랜스포트 노드 로그 위치")["reply"])

    def test_a_product_alone_is_the_searchs(self):
        # The admin's #782 decision: "vCenter 로그 위치" is the documents' question (KB 312194), not this table.
        for q in ("ESXi 호스트 로그 위치", "vCenter 로그 위치", "NSX 로그 위치", "vCenter 로그 파일 경로 어디"):
            with self.subTest(q=q):
                self.assertIsNone(self.kb.log_places(q))

    def test_english(self):
        out = self.rows("Where are the hostd logs?")
        self.assertIn("/var/log/hostd.log", out["reply"])
        self.assertTrue(out["reply"].startswith("Where"))

    def test_not_this_question(self):
        for q in ("hostd 로그 수집 방법", "hostd 상태 확인 방법", "vMotion 실패 로그 경로 어디야?", "NSX Edge 배포 실패 로그 위치",
                  "hostd 오류 로그 위치", "vpxd 로그 위치가 가득 찼어", "hostd 로그 공간 부족 위치", "esx08 로그 보여줘", "로그 위치", "vSphere HA 설정 방법", "api 로그 위치"):
            with self.subTest(q=q):
                self.assertIsNone(self.kb.log_places(q))

    def test_the_chips_are_the_headings_the_note_holds(self):
        # Admin QA of #801: "<label> 전체 보여줘" opened a host list (ESXi, vCenter) and a counter-question (NSX). The chip is the
        # heading with its page mark -- the form the search's own answers offer, which the knowledge base opens.
        self.assertEqual(self.rows("hostd 로그 위치")["next"], ["ESXi 호스트 로그 위치 (p.1) 보여줘"])
        self.assertEqual(self.rows("vmkernel 로그 위치")["next"],
                         ["ESXi 호스트 로그 위치 (p.1) 보여줘", "NSX 로그 위치 (p.3) 보여줘"])
        for q in ("hostd 로그 위치", "vmkernel 로그 위치", "vpxd 로그 경로", "NSX Manager 로그 어디"):
            with self.subTest(q=q):
                self.assertFalse([c for c in self.rows(q)["next"] if "전체" in c])

    def test_no_note_no_answer(self):
        tmp, kb = _kb(NOTE, "kb-something-else")
        self.addCleanup(tmp.cleanup)
        self.assertIsNone(kb.log_places("hostd 로그 위치"))

    def test_the_dictionary_is_the_note(self):
        # A row added to the note is found with no code change; nothing about hostd or envoy is written in kb.py.
        note = NOTE.replace("| ESXi 트랜스포트 노드", EXTRA_ROW + "| ESXi 트랜스포트 노드")
        tmp, kb = _kb(note)
        self.addCleanup(tmp.cleanup)
        out = kb.log_places("envoy 로그 위치")
        self.assertIsNotNone(out)
        self.assertIn("/var/log/envoy/envoy.log", out["reply"])
        self.assertIsNone(self.kb.log_places("envoy 로그 위치"))

    def test_answer_takes_it_first(self):
        out = self.kb.answer("hostd 로그 위치")
        self.assertEqual(out["used"]["matched_by"], "log-component")

    def test_asks_log_place_shape(self):
        for q in ("hostd 로그 위치", "hostd log location", "vpxd 로그 어디", "hostd 로그 경로"):
            self.assertTrue(asks_log_place(q), q)
        for q in ("hostd 재시작 방법", "VM 목록 보여줘", "로그 수집 방법"):
            self.assertFalse(asks_log_place(q), q)

    def test_parse_reads_the_tables(self):
        places = parse_log_places([("opsnote-x", s.split("\n", 1)[0], s) for s in NOTE.split("## ")[1:]])
        self.assertEqual([len(p.rows) for p in places], [4, 3, 3])
        self.assertEqual(parse_log_places([("kb-1", "ESXi 호스트 로그 위치", NOTE)]), [])


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL)), "no opsnote bundle")
class TestRealNote(unittest.TestCase):

    def test_the_shipped_note(self):
        kb = KnowledgeBase(source=REAL).load()
        for q, path in (("hostd 로그 위치", "/var/log/hostd.log"), ("vpxd 로그 위치", "vpxd"),
                        ("NSX Manager 로그 위치", "/var/log/proton/nsxapi.log")):
            with self.subTest(q=q):
                out = kb.log_places(q)
                self.assertIsNotNone(out)
                self.assertIn(path, out["reply"])


if __name__ == "__main__":
    unittest.main()
