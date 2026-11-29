"""#830 N-29: an NTP read that answered 200 without the server list was "(없음)" -- no NTP servers set.

GET .../node/services/ntp answers NodeNtpServiceProperties; a body without `service_properties` (or without `servers` in it,
or with `servers: null`) carries nothing about the servers, and ntp_row read it as an empty list. Only a list that is there
and empty is "(없음)"; the rest is "읽지 못함" for a manager node and "읽지 못함(응답에 NTP 서버 목록 없음)" for an Edge, and the
headlines count it as unread. Not seen on a lab yet: the bodies below follow the spec.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ntp_no_list_n29
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.routes import edge_ntp_row, ntp_row  # noqa: E402
import test_ga3_765 as E  # noqa: E402
import test_nsx_ntp_553 as M  # noqa: E402

RUNNING = {"runtime_state": "running", "health": "STABLE"}
NO_LIST = ({"service_name": "ntp"}, {"service_name": "ntp", "service_properties": {}},
           {"service_name": "ntp", "service_properties": {"start_on_boot": True}},
           {"service_name": "ntp", "service_properties": {"servers": None, "start_on_boot": True}},
           {"service_name": "ntp", "service_properties": None},
           # #836 review P3-1: main split a string into letters ("n, t, p, …") and raised on a non-object.
           {"service_name": "ntp", "service_properties": {"servers": "ntp1.lab"}},
           {"service_name": "ntp", "service_properties": "x"})


class TheRow(unittest.TestCase):

    def test_a_body_without_the_list_is_unread_not_none(self):
        for body in NO_LIST:
            with self.subTest(body=body):
                self.assertEqual(ntp_row("a", body, RUNNING)["servers"], "읽지 못함")
                self.assertEqual(edge_ntp_row("a", body, RUNNING)["servers"], "읽지 못함(응답에 NTP 서버 목록 없음)")

    def test_an_empty_list_is_still_none(self):
        body = {"service_name": "ntp", "service_properties": {"servers": [], "start_on_boot": False}}
        self.assertEqual(ntp_row("a", body, RUNNING), {"node": "a", "servers": "(없음)", "service": "실행 중", "start_on_boot": "아니오"})
        self.assertEqual(edge_ntp_row("a", body, RUNNING)["servers"], "(없음)")

    def test_the_boot_setting_is_kept_when_the_list_is_missing(self):
        row = ntp_row("a", {"service_properties": {"start_on_boot": True}}, RUNNING)
        self.assertEqual(row["start_on_boot"], "예")

    def test_a_failed_read_is_said_as_before(self):
        self.assertEqual(ntp_row("a", {"error": "x"}, RUNNING)["servers"], "읽지 못함")
        self.assertTrue(edge_ntp_row("a", {"error": "x"}, RUNNING)["servers"].startswith("읽지 못함("))


class TheAnswers(unittest.TestCase):

    def test_a_manager_node_without_the_list_is_an_unread_node(self):
        fake = M.three_nodes(n3=((200, {"service_name": "ntp"}), M.state("running")))
        out = M.ask("NSX Manager NTP 상태", fake)
        self.assertIn("| ks-nsx9-mgr-03 | 읽지 못함 | 실행 중 |", M.table_of(out))
        self.assertNotIn("(없음)", M.table_of(out))
        self.assertIn("읽지 못한 노드 1: ks-nsx9-mgr-03", out["headline"])
        self.assertTrue(out["headline"].startswith("NSX 매니저 NTP 서버 ntp1.rainbow.lab"), out["headline"])

    def test_every_manager_node_without_the_list_is_not_no_setting(self):
        fake = M.three_nodes(**{f"n{i}": ((200, {"service_name": "ntp"}), M.state("running")) for i in (1, 2, 3)})
        head = M.ask("NTP 서버 보여줘", fake)["headline"]
        self.assertNotIn("설정 없음", head)

    def test_an_edge_without_the_list_leads_the_headline_as_unread(self):
        answers = E.edges(2)
        answers[f"{E.M}/transport-nodes/tn-en02/node/services/ntp"] = (200, {"service_name": "ntp"})
        out = E.ask("엣지 노드 NTP 서버", E.Nsx(answers))
        self.assertIn("| ks-en02 | 읽지 못함(응답에 NTP 서버 목록 없음) | 실행 중 |", out["data"]["table"])
        self.assertTrue(out["headline"].startswith("Edge 노드 2대 중 1대의 NTP 를 읽지 못함: ks-en02"), out["headline"])
        self.assertIn("읽은 노드 1대: NTP 서버 ntp1.lab", out["headline"])

    def test_every_edge_without_the_list_is_not_no_setting(self):
        answers = E.edges(2)
        for i in (1, 2):
            answers[f"{E.M}/transport-nodes/tn-en0{i}/node/services/ntp"] = (200, {"service_name": "ntp", "service_properties": {}})
        head = E.ask("엣지 노드 NTP 서버", E.Nsx(answers))["headline"]
        self.assertNotIn("설정 없음", head)
        self.assertIn("NTP 를 읽지 못함", head)


if __name__ == "__main__":
    unittest.main()
