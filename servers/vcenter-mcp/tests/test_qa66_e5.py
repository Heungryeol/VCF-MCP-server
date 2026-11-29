"""QA #66 E5f (2026-10-24), reproduced offline through the gateway harness.

"포트 그룹 목록 보여줘" was no_match: spaced or English spellings scored only
generic words. A bare port group list is the distributed port group sweep.

Also the QA on #72 follow-ups that outlived the remedy-to-document rule
(removed before merge, to be redesigned on search): a failed answer forgets
the question before it (N3), and the rest after a KB miss ends here (N5).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_qa66_e5
"""
import asyncio
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))

PORTGROUP_LISTS = ("포트 그룹 목록 보여줘", "포트그룹 목록 보여줘", "portgroup 목록", "port group list",
                   "분산 포트 그룹 목록", "포트 그룹 보여줘", "port groups")


def build(kb_source=""):
    import demo_dryrun
    from vcenter_mcp.config import Config
    from vcenter_mcp.spec_index import ApiIndex
    from vcenter_mcp.tools import ToolService
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                 lean_tools=True, turn_memory="global", kb_source=kb_source, kb_response_chars=2400,
                 kb_translate="all")
    svc = ToolService(cfg, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def ask(svc, sentence):
    from vcenter_mcp.tools import slim_result
    return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))


class TestABarePortGroupListIsTheDistributedPortGroups(unittest.TestCase):

    def test_every_spelling_lists_the_distributed_port_groups(self):
        svc = build()
        for q in PORTGROUP_LISTS:
            out = ask(svc, q)
            self.assertIsNone(out.get("error"), q)
            self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", q)
            table = (out.get("data") or {}).get("table", "")
            self.assertIn("| switch |", table, q)
            self.assertIn("vmotion-pg", table, q)

    def test_the_bare_list_says_standard_port_groups_are_not_in_it(self):
        # QA on #72 N7: a distributed-only table was called "포트 그룹 목록".
        svc = build()
        for q in ("포트 그룹 목록 보여줘", "포트그룹 목록", "port group list"):
            head = ask(svc, q).get("headline", "")
            self.assertIn("3개", head, q)
            self.assertIn("표준 스위치 포트그룹", head, q)
        self.assertNotIn("표준", ask(svc, "분산 포트 그룹 보여줘").get("headline", ""))

    def test_standard_or_policy_port_group_questions_are_not_the_distributed_list(self):
        svc = build()
        for q in ("표준 포트 그룹 목록", "포트 그룹 보안 정책 보여줘", "표준 스위치 포트 그룹 보여줘"):
            table = str((ask(svc, q).get("data") or {}))
            self.assertNotIn("vmotion-pg", table, q)

    def test_port_groups_seen_from_vms_or_hosts_stay_where_they_were(self):
        from vcenter_mcp.tools import _BARE_PORTGROUP_LIST, _NOT_PORTGROUP_LIST
        for q in ("포트그룹별로 어느 VM이 붙어 있는지 보여줘", "esx11 포트그룹 변경 이력",
                  "esx08 vmk 포트그룹 MTU", "VM 별 포트 그룹", "포트그룹 만드는 방법"):
            self.assertTrue(_BARE_PORTGROUP_LIST.search(q) and _NOT_PORTGROUP_LIST.search(q), q)


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestFollowUpsWithTheDocumentsLoaded(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._cache = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._cache.name, "kb.json")
        cls.svc = build(KBDIR)

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._cache.cleanup()

    def test_a_failed_answer_forgets_the_question_before_it(self):
        # QA on #72 N3: "해결 방법" after a not_found opened the remedy of the
        # question before it.
        self.assertEqual(ask(self.svc, "There is no more space for virtual disk 오류 해결 방법").get("source"), "kb")
        self.assertTrue(ask(self.svc, "esx99 상태 보여줘").get("error"))
        self.assertEqual(ask(self.svc, "해결 방법").get("error"), "no_previous_question")

    def test_rest_after_a_kb_miss_ends_without_calling_itself_again(self):
        # QA on #72 N5: the other-tool hand-over named vcenter_query itself.
        ask(self.svc, "KB 999999 보여줘")
        out = ask(self.svc, "나머지 보여줘")
        self.assertNotIn("redirect", out)
        self.assertIn("이어서 보여줄 내용이 없습니다", out.get("headline", ""))


if __name__ == "__main__":
    unittest.main()
