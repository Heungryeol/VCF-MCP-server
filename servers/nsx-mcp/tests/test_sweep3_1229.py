"""The 159 sweep of 12-29, third round: a period dropped from the alarm table, a host taken for a manager, and the count of the documents taken for the
follow-up of the answer before it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep3_1229
"""
import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import asked_short as A                      # noqa: E402
from nsx_mcp.config import Config                         # noqa: E402
from nsx_mcp.spec_index import ApiIndex                   # noqa: E402
from nsx_mcp.tools import ToolService, wire_len           # noqa: E402
from test_sweep_1229 import ask, column, refusing         # noqa: E402


class TestAlarmsOfAPeriod(unittest.TestCase):
    def test_the_first_words_say_it_is_not_cut_to_it(self):
        plain = ask("NSX 알람")
        for q, said in (("어제 NSX 알람", "어제"), ("이번 주 NSX 알람 몇 건", "이번 주"), ("지난달 NSX 알람 몇 건", "지난달"), ("오늘 NSX 알람", "오늘"), ("최근 24시간 NSX 알람", "최근 24시간"),
                        ("11월 NSX 알람", "11월"), ("last week NSX alarms", "last week"), ("어제 말고 오늘 NSX 알람", "오늘")):
            out = ask(q)
            self.assertTrue(out["headline"].startswith(f"지금 열린 알람만 읽습니다 — '{said}' 기간으로는 거르지 않았고"), out["headline"])
            self.assertTrue(out["headline"].endswith(plain["headline"]), q)
            self.assertEqual(out["data"], plain["data"], q)
        self.assertLessEqual(wire_len(ask("최근 24시간 NSX 알람", cap=1500)), 1500)

    def test_where_the_resolved_ones_are_in_it_that_is_not_denied(self):
        for q in ("전체 NSX 알람 어제", "어제 해결된 NSX 알람"):
            head = ask(q)["headline"]
            self.assertTrue(head.startswith("'어제' 기간으로는 거르지 않았습니다"), head)
            self.assertNotIn("열린 알람만", head)

    def test_none_found_says_it_too(self):
        for q in ("어제 low 알람", "어제 esx99 알람"):
            self.assertTrue(ask(q)["headline"].startswith("지금 열린 알람만 읽습니다 — '어제'"), q)

    def test_no_period_is_as_it_was(self):
        for q in ("NSX 알람", "열린 알람 보여줘", "최근 NSX 알람", "심각한 NSX 알람", "30일 이내 만료 인증서 알람", "NSX 알람 정의 보여줘", "월요일 알람"):
            self.assertEqual(A.alarms_of(q), "", q)

    def test_a_long_sentence_is_quick(self):
        began = time.process_time()
        for q in ("어제" + " " * 1000 + "알람", "지난 " * 400, "nsx " * 400):
            A.alarms_of(q), A.state_of_node(q, "esx10"), A.counts_documents(q)
        self.assertLess(time.process_time() - began, 1.0)


class TestAHostsState(unittest.TestCase):
    def test_it_is_the_transport_nodes(self):
        for q, name in (("esx10 nsx 상태", ""), ("esx10 NSX 상태 알려줘", ""), ("esx10 의 NSX 상태", ""), ("esx10 nsx 상태", "esx10"), ("nsx 상태", "esx10")):
            out = ask(q, name=name)
            self.assertTrue(out["headline"].startswith("'esx10' 은(는) NSX 매니저가 아니라 트랜스포트 노드라"), out["headline"])
            self.assertEqual(column(out), ["esx10.rainbow.lab"], q)
            self.assertEqual(out["data"], ask("esx10 트랜스포트 노드 상태")["data"], q)

    def test_a_name_that_is_neither(self):
        self.assertEqual(ask("esx77 nsx 상태")["headline"], "'esx77' 이름의 매니저 노드(은)는 없습니다. 같은 이름의 트랜스포트 노드(호스트·엣지)도 없습니다.")

    def test_a_list_that_was_not_read_is_not_none(self):
        with refusing("/transport-nodes"):
            head = ask("esx10 nsx 상태")["headline"]
        self.assertIn("읽지 못했습니다", head)
        self.assertNotIn("도 없습니다", head)

    def test_other_sentences_are_left(self):
        for q in ("esx10 빼고 nsx 상태", "esx10 말고 nsx 상태", "esx10 nsx 매니저 상태", "esx10 nsx 버전", "esx10 nsx 상태 점검 방법", "esx10 nsx 상태 이력", "어제 esx10 nsx 상태", "esx10 이랑 esx11 nsx 상태"):
            self.assertFalse(A.state_of_node(q, "esx10"), q)


def with_documents():
    here = tempfile.mkdtemp()
    with open(os.path.join(here, "456648.md"), "w", encoding="utf-8") as f:
        f.write("# NSX certificate replacement\n\n## Resolution\n\nReplace the certificate from the NSX Manager.\n")
    svc = ToolService(Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True, read_only=True,
                             spec_source="/nonexistent", kb_source=here), ApiIndex(), D.FakeNsx())
    shutil.rmtree(here, ignore_errors=True)
    return svc


class TestTheCountOfTheDocuments(unittest.TestCase):
    def test_it_is_no_follow_up(self):
        for q in ("KB 문서 몇 개야?", "KB 문서 몇 개 있어?", "문서 몇 편 있어?"):
            svc = with_documents()
            asyncio.run(svc.query(request="NSX 알람"))
            with mock.patch.object(svc, "_solution_for_last", side_effect=AssertionError(q)):
                self.assertIn("문서", str(asyncio.run(svc.query(request=q))), q)
            self.assertEqual(svc._last_question[0], "NSX 알람", q)

    def test_what_is_about_that_answer_still_is(self):
        for q in ("관련 문서 몇 개야?", "해결 방법 KB 문서", "KB 문서 보여줘", "어떤 KB 봐야 해?", "해결 방법 알려줘"):
            self.assertFalse(A.counts_documents(q), q)


if __name__ == "__main__":
    unittest.main()
