"""NSX Edge (re)deploy failures (admin 2026-11-15): the KBs by symptom, and a Broadcom support request when none matches.

"Edge 배포 실패" without its error text opened KB 414456 (a VCF Installer image problem) as the answer. The 77 Edge
deploy-failure KBs (nsx/kb and the SDDC Manager ones of vcf/kb, R671-4) are in kb/nsx/addon-nsx-edge-deploy-20261115.tar.gz; a sentence that carries its error text still
opens its one KB through the search.
"""
import asyncio
import os
import tempfile
import unittest

import demo_dryrun
from nsx_mcp.config import Config
from nsx_mcp.kb import EDGE_DEPLOY_GROUPS, KnowledgeBase, _wire, asks_edge_deploy_failure, asks_edge_deploy_history
from nsx_mcp.spec_index import ApiIndex
from nsx_mcp.tools import ToolService, slim_result

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "nsx"))
ADDON = os.path.join(KBDIR, "addon-nsx-edge-deploy-20261115.tar.gz")

GENERIC = ("Edge 배포 실패", "NSX Edge 배포 실패 원인", "Edge 노드 배포가 안 돼", "엣지 배포 실패했어", "Edge 재배포 실패",
           "Edge 노드 재배포 실패 원인", "edge-01 재배포 실패했어?", "NSX Edge 설치 실패", "Edge 클러스터 배포 실패",
           "SDDC Manager 에서 Edge 클러스터 배포 실패", "Edge 배포 오류", "NSX Edge deployment failed", "edge deploy fails",
           "Edge 배포 실패 해결 방법",
           # R671-1: the product and object words an operator adds, and the polite and written "failed".
           "Edge 배포 실패 VCF 9", "Edge 노드 배포 실패 (VCF 9.0)", "Edge 배포 실패 vCenter 에서", "NSX Edge OVA 배포 실패",
           "Bare Metal Edge 설치 실패", "Edge appliance deployment failed", "Edge transport node deployment failed",
           "Edge deployment failure troubleshooting", "Edge 재배포가 안 됩니다", "Edge 배포 안 됩니다", "Edge 재배포 안됩니다",
           "Edge 배포 불가",
           # R671-9: a time or a log word without a look-up form is a failure being told, and an upgrade before it too.
           "최근 Edge 배포가 실패했는데 원인이 뭐야", "오늘 Edge 재배포가 실패했어", "Edge 배포 실패 로그 위치",
           "NSX 업그레이드 후 Edge 재배포 실패", "어제부터 Edge 노드 배포가 안 됩니다",
           # R671-12: the groups' own words are not error text.
           "Edge 클러스터 배포 BGP 검증 실패", "Edge 배포 실패 TEP",
           # R671-13: a request for documents or a fix stays the list's, with a time or a look-up word beside it.
           "어제부터 Edge 배포가 계속 실패하는데 관련 KB 있어?", "오늘 Edge 재배포 실패했는데 해결 방법 있어?",
           "Edge deployment failed last night, any fix?", "Edge 배포 실패 건 해결 방법",
           # R671-14
           "Edge 노드 배포 precheck 실패", "Edge cluster deployment validation failed")


class TestTheSentence(unittest.TestCase):

    def test_a_failed_edge_deploy_without_its_error_text(self):
        for q in GENERIC:
            with self.subTest(q):
                self.assertTrue(asks_edge_deploy_failure(q))

    def test_its_error_text_a_kb_number_another_object_or_no_failure_is_not(self):
        for q in ("Edge 노드 배포 시 OVF certificate validation failed 오류",
                  "Edge 배포 중 Host did not have any virtual network defined 오류", "Edge 배포 실패 KB 424034",
                  'Edge 배포 실패 "Delete Failed"', "esx08 배포 실패", "Edge 배포 방법", "Edge 노드 재배포 방법",
                  "Edge VM vMotion 실패", "Edge 노드 업그레이드 실패", "Edge 노드 상태 보여줘", "어제 재배포한 엣지",
                  # R671-6: this environment's history, and other things "deployed" on an Edge.
                  "Edge 배포 실패 이력", "어제 Edge 배포 실패한 것 있어?", "지난주 Edge 배포 실패 건", "Edge 배포 실패 로그 보여줘",
                  "Edge 배포 실패 몇 건?", "최근 Edge 배포 실패 알람 보여줘", "Edge 로드밸런서 배포 실패", "Edge 방화벽 규칙 배포 실패",
                  "Edge 업그레이드 설치 실패", "Edge 패치 설치 실패"):
            with self.subTest(q):
                self.assertFalse(asks_edge_deploy_failure(q))

    def test_every_group_names_distinct_articles(self):
        ids = [i for _, _, group, _ in EDGE_DEPLOY_GROUPS for i in group]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 77)


@unittest.skipUnless(os.path.isfile(ADDON), "kb/nsx Edge add-on bundle not in this checkout")
class TestWithTheBundle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("NSX_KB_CACHE")
        os.environ["NSX_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("NSX_KB_CACHE", None)
        else:
            os.environ["NSX_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def kb(self):
        if not hasattr(type(self), "_kb"):
            type(self)._kb = KnowledgeBase(source=KBDIR, min_score=0.5).load()
        return type(self)._kb

    def ask(self, q, svc=None):
        # A fresh service per sentence: a KB left open by the one before reads an English sentence as its continuation.
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                     read_only=True, spec_source="/nonexistent", kb_source=KBDIR)
        svc = svc or ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        return slim_result(asyncio.run(svc.query(request=q, limit=20)))

    def service(self):
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                     read_only=True, spec_source="/nonexistent", kb_source=KBDIR)
        return ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def test_the_kbs_by_symptom_and_the_support_request(self):
        for q in ("Edge 배포 실패", "edge-01 재배포 실패했어?", "NSX Edge deployment failed"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn("Broadcom KB 77편을 증상 10묶음으로", out["headline"])
                self.assertIn("SR 을 열어", out["headline"])
                # R671-3: the way on is the KB number, which the chips prove; error text does not always find its KB.
                self.assertIn("KB 번호로 물으면", out["headline"])
                self.assertNotIn("오류 문구를 그대로", out["headline"])
                self.assertEqual(len(out["data"]), len(EDGE_DEPLOY_GROUPS))
                self.assertIn("438297", " ".join(r["KB 번호"] for r in out["data"]))
                korean = q != "NSX Edge deployment failed"
                self.assertEqual(out["next"], ["KB 424034 요약해줘", "KB 450478 요약해줘", "KB 438297 요약해줘"] if korean
                                 else ["summarize KB 424034", "summarize KB 450478", "summarize KB 438297"])

    def test_the_whole_table_fits_the_deployed_budget(self):
        # NSX_KB_RESPONSE_CHARS in the deploy template is 2400: all ten groups, with or without their symptom texts.
        for q in ("Edge 배포 실패", "NSX Edge deployment failed"):
            with self.subTest(q):
                out = self.kb().edge_deploy_catalog(q, 2400)
                self.assertEqual(out["used"]["groups"], "10/10")
                self.assertNotIn("빠진 묶음", out["headline"])
                self.assertIn("note", out)                  # the full form: symptom texts and the note
                self.assertIn(" — ", out["data"][0]["증상(Symptom)"])

    def test_a_cap_says_what_it_left_out_and_keeps_the_group_asked_about(self):
        # R671-2: rows dropped under a cap left "77편" and "아래에 없으면 SR" standing over three rows.
        kb = self.kb()
        for cap in (1500, 1200, 1000):
            with self.subTest(cap):
                out = kb.edge_deploy_catalog("SDDC Manager 에서 Edge 클러스터 배포 실패", cap)
                wire = _wire({k: v for k, v in out.items() if not k.startswith("_")})
                shown = len(out["data"])
                self.assertLess(shown, 10)
                self.assertIn(f"{shown}묶음", out["headline"])
                self.assertIn("빠진 묶음", out["headline"])
                self.assertIn("빠진 묶음까지 보고도", out["headline"])
                if shown:
                    self.assertTrue(out["data"][0]["증상(Symptom)"].startswith("SDDC Manager"))
                self.assertLessEqual(wire, cap)
        for cap in (500, 300):
            tiny = kb.edge_deploy_catalog("Edge 배포 실패", cap)
            self.assertEqual(tiny["data"], [])
            self.assertIn("목록을 싣지 못했습니다", tiny["headline"])
            self.assertIn("SR 을 열어", tiny["headline"])

    def test_more_after_the_list_does_not_open_the_article_read_before_it(self):
        # R671-7: "KB 435668 요약해줘 -> Edge 배포 실패 -> 더 자세히" opened KB 435668's Resolution.
        svc = self.service()
        self.ask("KB 435668 요약해줘", svc)
        self.assertIn("Broadcom KB 77편", self.ask("Edge 배포 실패", svc)["headline"])
        after = self.ask("더 자세히", svc)
        self.assertNotIn("KB 435668", str(after.get("headline")) + str(after.get("data")))

    def test_the_list_marker_never_reaches_the_reply(self):
        # R671-11: the related-KB catch-up path returned "_forget_article": true to the model.
        import json
        for follow in ("관련 kb 찾아줘", "해결 방법 KB 찾아줘"):
            with self.subTest(follow):
                svc = self.service()
                self.ask("Edge 배포 실패", svc)
                self.assertNotIn("_forget_article", json.dumps(self.ask(follow, svc), ensure_ascii=False))
        self.assertNotIn("_forget_article", json.dumps(self.ask("Edge 배포 실패"), ensure_ascii=False))

    def test_this_environments_history_is_said_not_read(self):
        # #656 N-14: "Edge 배포 실패 이력" opened KB 414456, an unrelated article; the history is not read here.
        for q in ("Edge 배포 실패 이력", "어제 Edge 배포 실패한 것 있어?", "Edge 배포 실패 몇 건?", "지난주 Edge 배포 실패 건"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn("이 도구가 읽지 않습니다", out["headline"])
                self.assertNotIn("414456", str(out))
                self.assertIn("Edge 배포 실패", out.get("next") or [])
        # The alarms of this environment are still the alarm table; a failure told is still the list.
        self.assertNotIn("읽지 않습니다", self.ask("최근 Edge 배포 실패 알람 보여줘").get("headline", ""))
        self.assertIn("Broadcom KB 77편", self.ask("오늘 Edge 재배포가 실패했어")["headline"])

    def test_the_neighbours_of_the_history_keep_their_answers(self):
        # #684 review R684-1: an error text in a look-up sentence still opens its KB.
        out = self.ask("Edge 배포 중 OVF certificate validation failed 오류 이력")
        self.assertNotIn("읽지 않습니다", out.get("headline", ""))
        self.assertIn("424034", str(out))
        self.assertNotIn("읽지 않습니다", self.ask("어제 Edge 재배포 Delete Failed 오류 있었어").get("headline", ""))
        # R684-2: an alarm sentence is NSX's alarms, which this tool reads.
        for q in ("어제 Edge 배포 실패 알람 있었어?", "Edge 배포 실패 알림 있어?"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertNotIn("읽지 않습니다", str(out))
                self.assertEqual((out.get("used") or {}).get("query"), "alarms")      # the alarm table (R684r2-3)
        # R684-4: "내역" is "이력". R684r2-1: "몇 번·횟수" tell what happened -- the list, as on main.
        self.assertIn("이 도구가 읽지 않습니다", self.ask("Edge 배포 실패 내역")["headline"])
        for q in ("Edge 재배포를 몇 번 했는데 계속 실패해", "Edge 배포를 몇 번 시도했는데 계속 실패합니다",
                  "엣지 배포 몇 번 해도 실패", "Edge 배포가 몇 번이나 실패했어", "Edge 배포 재시도 횟수 초과로 실패"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        # R684r2-2: English plurals and an apostrophe are not error text.
        for q in ("how many edge deployments failed yesterday", "were there any edge deployment failures last week",
                  "what's the edge deployment failure history"):
            with self.subTest(q):
                self.assertIn("does not read the NSX Edge deploy history", self.ask(q)["headline"])

    def test_the_history_answers_chips_go_where_they_promise(self):
        # R684-3: the English chips are the route forms ("show edge node status" opened p.3954).
        out = self.ask("edge deployment failure history")
        self.assertIn("does not read the NSX Edge deploy history", out["headline"])
        self.assertIn("VCF Operations for Logs", out["headline"])                     # R684-8
        for chip, query in zip(out["next"][:2], ("transport_nodes", "alarms")):
            with self.subTest(chip):
                self.assertEqual((self.ask(chip).get("used") or {}).get("query"), query)  # R684r2-3: the route itself

    def test_the_records_named_beside_a_request_for_documents_are_the_history(self):
        # #656 N-16 (R671-15): the request for documents was read before the look-up, and the list answered as the history.
        for q in ("Edge 배포 실패 이력 조회 방법", "Edge 배포 실패 이력 왜 안 보여?", "Edge 배포 실패 몇 건인지 확인 방법",
                  "SDDC Manager 에서 Edge 배포 실패 이력 확인하는 방법", "Edge 배포 실패 이력 확인하는 방법 문서",
                  "어제 Edge 배포 실패한 것 왜 있어?", "how many edge deployments failed and why"):
            with self.subTest(q):
                self.assertIn("읽지 않" if "Edge 배포" in q else "does not read", str(self.ask(q)["headline"]))
        # #762 review R762-4: a cause, a fix or a removal asked beside the records is the articles' -- only the way to see
        # the records is the history's.
        for q in ("Edge 배포 실패 이력 관련 KB 있어?", "Edge 배포 실패 이력이 계속 남는데 원인이 뭐야?", "Edge 배포 실패 이력 삭제 방법",
                  "Edge 배포 실패 건수 줄이는 방법", "Edge 배포 실패 이력 보여줘 왜 실패했는지"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        self.assertFalse(asks_edge_deploy_history("show edge deploy failure history and cause"))
        # #762 review 2 R762r2-2·6·7: "정리해줘" asks for the records summed up, and "reason" was the history on main; a
        # removal or a reduction without "방법" is still the articles'.
        for q in ("Edge 배포 실패 이력 정리해줘", "Edge 배포 실패 이력 정리해서 보여줘", "Edge 배포 실패 내역 정리 부탁해",
                  "지난주 Edge 배포 실패 건 정리해줘", "Edge 배포 실패 이력 요약해줘"):
            with self.subTest(q):
                self.assertIn("이 도구가 읽지 않습니다", self.ask(q)["headline"])
        self.assertIn("does not read", self.ask("edge deploy failure history and reason")["headline"])
        # R762r3-4 n18: a removal asked of a bare "건" is the articles' too.
        for q in ("Edge 배포 실패 건 삭제해줘", "지난주 Edge 배포 실패 건 지워줘"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        for q in ("Edge 배포 실패 이력 정리 방법", "Edge 배포 실패 이력 정리하는 법", "Edge 배포 실패 이력 지워줘", "Edge 배포 실패 건수 줄여줘"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        # A bare "건", a time or a log word is still turned back to the list by a request for documents.
        for q in ("Edge 배포 실패 건 해결 방법", "지난주 Edge 배포 실패 건 원인 보여줘", "어제부터 Edge 배포가 계속 실패하는데 관련 KB 있어?",
                  "Edge 배포 실패 로그 확인 방법", "최근 Edge 배포 실패 알람 보여줘 해결 방법도"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])

    def test_a_count_asked_for_itself_is_the_history(self):
        # #656 N-20·N-21 (R684r3-3): only the asking endings; the words alone tell what happened (R684r2-1).
        for q in ("Edge 배포 실패 몇 번 했어?", "Edge 배포 몇 번 실패했어?", "Edge 배포가 몇 번 실패했는지 알려줘", "Edge 배포 실패 몇 번이야",
                  "최근 30일 Edge 배포 실패 횟수", "Edge 배포 실패 몇 회?", "지난주 Edge 배포 실패 횟수 알려줘"):
            with self.subTest(q):
                self.assertIn("이 도구가 읽지 않습니다", self.ask(q)["headline"])
        for q in ("Edge 배포가 몇 번이나 실패했어", "Edge 배포 몇 번째 실패야", "Edge 배포 실패가 몇 번 반복돼",
                  "Edge 노드 배포 실패 - 최대 재시도 횟수 초과", "Edge 배포 재시도 횟수를 초과했다고 실패", "Edge 배포 몇 회째 실패",
                  # #762 review R762-3: the ending must close the question.
                  "Edge 재배포를 몇 번 했어요 그래도 실패합니다", "Edge 재배포를 몇 번 했어도 계속 실패해",
                  "Edge 재배포 몇 번 했는지 모르겠는데 계속 실패해", "Edge 배포 실패 시 재시도 횟수 확인 방법",
                  "Edge 배포 실패 재시도 횟수 확인하는 법"):
            with self.subTest(q):
                self.assertTrue(asks_edge_deploy_failure(q))

    def test_a_count_asked_to_be_checked_is_the_history(self):
        # #762 review 2 R762r2-3: the command forms, not the way to check.
        for q in ("Edge 배포 실패 횟수 확인해줘", "Edge 배포 실패 횟수 좀 확인해 줄래?", "Edge 배포 몇 번 실패했는지 확인해줘",
                  "Edge 배포 몇 번 실패했는지 조회해줘", "Edge 배포 실패 몇 번인지 확인해줘", "Edge 배포 실패가 몇 번이었는지 알려줘",
                  "Edge 배포 실패 횟수 궁금해"):                                # R762r3-4 n24
            with self.subTest(q):
                self.assertIn("이 도구가 읽지 않습니다", self.ask(q)["headline"])

    def test_the_history_of_a_node_or_a_cluster_is_not_their_table(self):
        # #656 N-20 (R684-5): "6대 중 2대가 해당" under KB 414456's chip, read as two failures.
        for q in ("Edge 노드 배포 실패 이력 알려줘", "Edge 클러스터 배포 실패 이력 보여줘", "엣지 노드 재배포 실패 이력 보여줘"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn("이 도구가 읽지 않습니다", out["headline"])
                self.assertNotIn("414456", str(out))
        # The nodes asked for, with no record named, are still their table.
        for q in ("최근 배포 실패한 Edge 노드 보여줘", "어제 배포 실패한 Edge 노드 목록 보여줘", "최근 설치 실패한 Edge 노드 있어?"):
            with self.subTest(q):
                self.assertEqual((self.ask(q).get("used") or {}).get("query"), "transport_nodes")
        self.assertEqual((self.ask("엣지 노드 상태 보여줘").get("used") or {}).get("query"), "transport_nodes")

    def test_english_asks_with_its_word_order(self):
        # #656 N-20 (R684-6) and N-21 (R684r3-1).
        for q in ("failed edge deployments last week", "edge deployment failures in the last 7 days",
                  "did the edge deployment fail yesterday?", "has the edge deployment failed today?",
                  "how many edge redeployments failed", "were there edge redeployments that failed last week",
                  "failed edge deployment yesterday"):                      # the failure before the Edge alone (R762-9 m5)
            with self.subTest(q):
                self.assertIn("does not read the NSX Edge deploy history", self.ask(q)["headline"])
        for q in ("Edge deployment failed last night, any fix?", "NSX Edge deployment failed", "edge deploy fails"):
            with self.subTest(q):
                self.assertTrue(asks_edge_deploy_failure(q))

    def test_an_error_text_with_an_apostrophe_is_still_searched(self):
        # #656 N-21 (R684r3-2): an apostrophe inside a word is no quote, and the word around it is error text.
        for q in ("Edge 배포 실패 이력 - Couldn't connect to host", "Edge deploy failed with Couldn't find the specified datastore history"):
            with self.subTest(q):
                self.assertFalse(asks_edge_deploy_history(q))
                self.assertNotIn("읽지 않", str(self.ask(q).get("headline")))

    def test_a_short_message_of_plain_words_is_the_search(self):
        # #656 N-17 (R671-16): two of the checked-for words right before the failure are a message cut short.
        self.assertFalse(asks_edge_deploy_failure("Edge 노드 배포 시 OVF validation failed 오류"))
        self.assertIn("KB 424034", self.ask("Edge 노드 배포 시 OVF validation failed 오류")["headline"])
        # Its article is not loaded: the list, not the BGP flap KB the search ranks first. An Edge KB first is not enough
        # either: "validation failed" put KB 424034 (OVF) and KB 453657 (TEP) first (#762 review R762-1).
        for q in ("Edge 클러스터 배포 BGP routing validation failed for edge node", "Edge 배포 uplink validation failed",
                  "Edge 배포 precheck validation failed", "Edge 클러스터 배포 시 BGP validation failed",
                  "Edge cluster deployment BGP validation failed"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        # The operator's words around the message are not the message's (R762-1's neighbour).
        self.assertIn("KB 424034", self.ask("edge node deployments failed with OVF certificate validation failed")["headline"])
        self.assertTrue(asks_edge_deploy_failure("Edge cluster deployment validation failed"))

    def test_a_quoted_message_opens_the_kb_that_holds_it(self):
        # #656 N-21: "배포 실패" put KB 414456 (VCF Installer) first for any text the bundle does not hold word for word.
        for q, kb_no in (("Edge 배포 실패 이력 'Undeploy in Progress'", "411803"), ('Edge 배포 실패 "Undeploy in Progress"', "411803"),
                         ("Edge 배포 실패 이력 ‘Delete Failed’", "390376")):
            with self.subTest(q):
                self.assertTrue(self.ask(q)["headline"].startswith(f"KB {kb_no}"))
        # Held nowhere, or one word: the list, not KB 414456.
        for q in ("Edge 배포 실패 이력: can't find host", "Edge 배포 실패 이력 'Failed'", "Edge 배포 실패 - Couldn't connect to host"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn("Broadcom KB 77편", out["headline"])
                self.assertNotIn("414456", out["headline"])
        # Asked again by number in the person's language, each chip once (R762-5).
        for q in ("Edge 배포 실패 이력 'Undeploy in Progress'", "Edge 배포 실패 Registration Timedout"):
            with self.subTest(q):
                chips = self.ask(q).get("next") or []
                self.assertTrue(chips)
                self.assertEqual(len(chips), len(set(chips)))
                self.assertFalse([c for c in chips if c.startswith(("show ", "summarize "))], chips)
        # An error code names its KB by itself (R762-9 m8), and a KB outside the Edge list that holds the text opens (m9).
        self.assertIn("KB 446931", self.ask("Edge 배포 실패 UNABLE_TO_ISSUE_VMCA_SIGNED_CERTIFICATE")["headline"])
        self.assertIn("KB 327080", self.ask("Edge deployment failed with VM_DEPLOYMENT_FAILED")["headline"])
        self.assertIn("KB 443705", self.ask("Edge 배포 실패 'Create NSX Transport Node Collection'")["headline"])
        # #762 review 2 R762r2-1: the operator's values (a vmnic number, an address, a node name) and a plural are not
        # what the article is matched on.
        for q, kb_no in (("Edge 배포 실패 'The requested object : vmnic1 could not be found'", "445148"),
                         ("Edge cluster deployment fails with error: The requested object : vmnic5 could not be found", "445148"),
                         ('Edge 배포 실패 "Failed to Connect to Host 10.0.0.5 on Port 443"', "450608"),
                         ("Edge 배포 VDS uplink validation failed", "379590")):
            with self.subTest(q):
                self.assertIn(f"KB {kb_no}", self.ask(q)["headline"])
        # #762 review 3 R762r3-1: a value stands only where the article shows one, a bare number is the message itself, and
        # one common word left is no title named.
        for q in ("Edge 배포 실패 'Error code: 8327'", 'Edge 배포 실패 "Error Code 9999"', "Edge 배포 실패 '(Error code: 98)'",
                  "Edge 배포 실패 'Unable to find vmnic2'", "Edge 배포 실패 'Port 22: Connection timed out'",
                  "Edge 배포 실패 'Port 8080: Connection timed out'", "Edge 배포 실패 'Host 10.0.0.5 not reachable'",
                  "Edge 배포 실패 'Host esx-01 not reachable'", "Edge 배포 실패 'vmnic1 not found'",
                  'Edge 배포 실패 "Failed to Connect to Host 10.9.9.9 on Port 8443"',
                  "Edge 배포 실패 'error 500'"):                               # R762r3-4 n20: two other words at least
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        # R762r3-4 n19: the body's own value, in an article whose title is not the text.
        self.assertIn("KB 456669", self.ask("Edge 배포 실패 'Error Code 8508'")["headline"])
        self.assertIn("KB 388351", self.ask('Edge 클러스터 배포 실패 "Failed to validate the BGP Route Distribution result for edge node '
                                             'with ID 5f2c1a7e-0b1d-4c2a-9d1e-1a2b3c4d5e6f"')["headline"])
        self.assertIn("KB 432657", self.ask("Edge 배포 실패 MessagingException")["headline"])
        # #762 review 4 R762r4-1·4: a value and a small word are no message ("is" counted, "down" met "downloaded" in KB
        # 414456); R762r4-3: Tier-1 is not Tier-0, and "vc01" is not the article's "nsx".
        for q in ("Edge 배포 실패 'vmnic1 is down'", "Edge 배포 실패 'esx-01 is down'", "Edge 배포 실패 'uplink-1 is down'",
                  "Edge 배포 실패 'vmnic0 down'", "Edge 배포 실패 'edge-01 down'",
                  "Edge 배포 실패 'Create NSX Tier-1 Locale Services'", "Edge 배포 실패 'disabled IPv6 assignment'",
                  "Edge 배포 실패 'Unable to reach edge vc01 inventory'"):
            with self.subTest(q):
                self.assertIn("Broadcom KB 77편", self.ask(q)["headline"])
        # R762r4-2: one word left is still the title's when the search opened that article. A placeholder in braces.
        self.assertIn("KB 450608", self.ask("Edge 배포 실패 port 443")["headline"])
        self.assertIn("KB 386257", self.ask("Edge 배포 실패 'Update VLAN Portgroup for Vds sfo-m01-cl01-vds01 in Inventory failed'")["headline"])
        # The articles that held their text before still open.
        self.assertIn("KB 438297", self.ask("Edge 배포 중 Host did not have any virtual network defined 오류")["headline"])
        self.assertIn("KB 405309", self.ask("Edge 배포 중 Validate IP Address Conflicts 실패")["headline"])

    def test_the_error_text_opens_its_one_kb(self):
        self.assertIn("KB 424034", self.ask("Edge 노드 배포 시 OVF certificate validation failed 오류")["headline"])
        self.assertIn("KB 438297", self.ask("Edge 배포 중 Host did not have any virtual network defined 오류")["headline"])

    def test_a_chip_opens_its_kb(self):
        self.assertTrue(self.ask("KB 450478 요약해줘")["headline"].startswith("KB 450478"))


if __name__ == "__main__":
    unittest.main()
