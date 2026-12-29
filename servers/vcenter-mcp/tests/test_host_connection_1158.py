"""The hosts by their connection to vCenter (QA of #1158, P3): "연결 끊긴 호스트 있어?" gave every host, with no word that the
condition was not applied -- and "유지보수 모드 아닌 호스트" gave the hosts that ARE in maintenance.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_host_connection_1158
"""
import asyncio
import copy
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from vcenter_mcp import host_connection as H                     # noqa: E402
from vcenter_mcp import host_info, vim_client                    # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                     # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len              # noqa: E402

APART = ("연결 끊긴 호스트 있어?", "연결이 끊긴 호스트 보여줘", "연결 끊긴 ESXi 호스트 목록", "호스트 중 연결 끊긴 거 있어?", "끊긴 호스트 몇 대야?",
         "지금 연결이 끊어진 호스트가 있나요?", "연결 상태가 끊긴 호스트 있어?", "혹시 연결 끊긴 호스트들 있는지 확인해줘", "vCenter 연결 끊긴 호스트 있어?",
         "연결 안 된 호스트 있어?", "연결 안된 호스트", "연결되지 않은 호스트 목록", "접속 안 되는 호스트 알려줘", "응답 없는 호스트 있어?",
         "응답하지 않는 ESXi 호스트 목록 보여줘", "not responding 호스트", "연결 끊김 호스트 있어?", "연결 끊김 상태인 호스트", "응답 없음 상태인 호스트", "연결이 끊어진 ESXi 있어?", "끊긴 ESXi 목록",
         "which hosts are disconnected?", "hosts not connected", "연결된 호스트 말고 보여줘")
CONNECTED = ("연결된 호스트만 보여줘", "연결된 호스트 몇 대야?", "연결 끊긴 호스트 빼고 보여줘", "연결 안 된 호스트 제외하고 보여줘", "안 끊긴 호스트",
             "끊기지 않은 호스트 보여줘", "연결 끊긴 호스트 말고 나머지 보여줘")
UNREAD = ("어제 연결 끊긴 호스트 있어?", "연결 끊긴 적 있는 호스트", "연결 끊긴 호스트 조치 방법", "NIC 연결 끊긴 호스트 있어?", "스토리지 연결 끊긴 호스트",
          "연결 끊긴 호스트 어느 클러스터야?", "연결 끊긴 호스트 전원 상태", "esx08 말고 연결 끊긴 호스트", "연결 끊긴 호스트 말고도 있어?", "연결 끊긴 호스트의 VM 목록",
          "전원 꺼진 호스트 중 연결 끊긴 것", "연결 끊긴 호스트 빼지 말고 보여줘", "연결 끊긴 호스트 제외하지 말고 전부", "연결 끊긴 호스트 빼도 돼?",
          "연결 끊긴 호스트 제외됐어?", "호스트 연결이 왜 끊겨?", "연결 끊겼던 호스트", "호스트 연결이 끊어졌는지 확인해줘", "esx08 호스트 응답이 없어")
NOTHING = ("호스트 연결 상태 보여줘", "모든 호스트 연결돼 있어?", "ESXi 호스트 목록이랑 연결 상태 보여줘", "web-01 에 연결된 호스트",
           "데이터스토어에 연결된 호스트", "스위치 연결된 호스트", "연결 끊긴 VM 있어?", "호스트 목록 보여줘", "유지보수 모드인 호스트 있어?", "연결 끊긴 것 있어?", "")


def ask(question, states=("CONNECTED", "DISCONNECTED", "CONNECTED", "NOT_RESPONDING"), cap=8000, limit=15, then=(), catalogue=None):
    """The question (and what follows it) asked of the demo with its four hosts in `states`; the last answer."""
    service = D.build(cap)
    send = service.client.send

    async def sent(prepared):
        status, payload, headers = await send(prepared)
        if isinstance(payload, list) and payload and "connection_state" in payload[0]:
            payload = [dict(row, connection_state=state) for row, state in zip(payload, states)]
        return status, payload, headers
    service.client.send = sent
    if catalogue:
        catalogue(service)

    async def run():
        out = await service.query(request=question, limit=limit)
        for more in then:
            out = await service.query(request=more, limit=limit)
        return out
    return slim_result(asyncio.run(run()))


def like_vcenter_91(service):
    """The host operations of vCenter 9.1's catalogue beside the demo's own: the reports of single hosts that "hosts" finds, and
    the host list's own filter by connection state, answered as vCenter does (159, 12-23)."""
    spec = copy.deepcopy(D.SPEC)
    spec["paths"]["/api/vcenter/host"]["get"]["parameters"].append(
        {"name": "connection_states", "in": "query",
         "schema": {"type": "array", "items": {"type": "string", "enum": ["CONNECTED", "DISCONNECTED", "NOT_RESPONDING"]}}})
    needs = [{"name": "spec", "in": "query", "required": True, "schema": {"type": "string"}}]
    spec["paths"].update({
        "/api/esx/settings/inventory/reports/summary/hosts": D.op("get_reports_summary_hosts", needs),
        "/api/esx/settings/clusters/{cluster}/reports/hosts": D.op("get_cluster_reports_hosts", D.path_param("cluster")),
        "/api/esx/hcl/hosts/{host}/compatibility-releases": D.op("get_hcl_hosts_compatibility_releases", D.path_param("host")),
        "/api/esx/hcl/hosts/{host}/compatibility-report": D.op("get_hcl_hosts_compatibility_report", D.path_param("host"))})
    index = ApiIndex()
    index.add_spec(spec, "vcenter")
    service.index = index
    send = service.client.send

    async def sent(prepared):
        status, payload, headers = await send(prepared)
        wanted = (prepared.query or {}).get("connection_states")
        if wanted and isinstance(payload, list):
            payload = [row for row in payload if row.get("connection_state") in wanted]
        return status, payload, headers
    service.client.send = sent


def shown(answer):
    data = answer.get("data")
    return re.findall(r"\| (esx\d+)", str(data.get("table"))) if isinstance(data, dict) else []


class TestWhichHosts(unittest.TestCase):
    def test_what_each_sentence_asks(self):
        for sentences, want in ((APART, H.APART), (CONNECTED, H.CONNECTED), (UNREAD, H.UNREAD), (NOTHING, "")):
            for q in sentences:
                with self.subTest(q):
                    self.assertEqual(H.asked(q), want)

    def test_the_hosts_vcenter_cannot_reach(self):
        for q in ("연결 끊긴 호스트 있어?", "연결 안 된 호스트 있어?", "응답 없는 호스트 있어?", "연결되지 않은 호스트 목록", "연결된 호스트 말고 보여줘"):
            with self.subTest(q):
                got = ask(q)
                self.assertEqual(got["headline"], "전체 4대 중 연결되지 않은 호스트 2대입니다.")
                self.assertEqual(shown(got), ["esx09", "esx11"])
                self.assertIn("NOT_RESPONDING", str(got["data"]))              # the column tells the two states apart

    def test_the_same_in_english(self):
        # QA of #1178: "hosts" with no "list" or "esxi" beside it was no_match.
        for q in ("which hosts are disconnected?", "hosts not connected", "not responding hosts", "show disconnected hosts", "are there any disconnected hosts?"):
            with self.subTest(q):
                got = ask(q)
                self.assertEqual(got["headline"], "전체 4대 중 연결되지 않은 호스트 2대입니다.")
                self.assertEqual(shown(got), ["esx09", "esx11"])
        self.assertEqual(ask("which hosts are connected?")["headline"], "전체 4대 중 연결된 호스트 2대입니다.")
        self.assertEqual(len(shown(ask("how many hosts are there?"))), 4)
        for q in ("hosts", "how many hosts are vulnerable?"):
            with self.subTest(q):
                self.assertEqual(ask(q).get("error"), "no_match")

    def test_the_same_with_vcenters_own_catalogue(self):
        # 159 on #1178: needs_identifiers. With the reports in the catalogue, and the list's filter in it, every form is the same answer.
        for q in ("which hosts are disconnected?", "hosts not connected", "not responding hosts", "show disconnected hosts", "are there any disconnected hosts?",
                  "disconnected esxi hosts", "not responding 호스트", "연결 끊긴 호스트 있어?"):
            with self.subTest(q):
                got = ask(q, catalogue=like_vcenter_91)
                self.assertEqual(got["headline"], "전체 4대 중 연결되지 않은 호스트 2대입니다.")
                self.assertEqual(shown(got), ["esx09", "esx11"])
        for q in ("which hosts are connected?", "연결된 호스트만 보여줘"):
            with self.subTest(q):
                self.assertEqual(ask(q, catalogue=like_vcenter_91)["headline"], "전체 4대 중 연결된 호스트 2대입니다.")
        self.assertEqual(len(shown(ask("how many hosts are there?", catalogue=like_vcenter_91))), 4)
        # The condition not read: every host, and said so.
        got = ask("list hosts disconnected yesterday", catalogue=like_vcenter_91)
        self.assertEqual(len(shown(got)), 4)
        self.assertTrue(got["headline"].endswith(H.UNFILTERED), got["headline"])
        # Another sentence with "hosts" in it is searched for as it was.
        self.assertEqual(ask("vulnerable hosts", catalogue=like_vcenter_91).get("error"), "needs_identifiers")

    def test_none_is_said_as_none(self):
        got = ask("연결 끊긴 호스트 있어?", states=("CONNECTED",) * 4)
        self.assertEqual(got["headline"], "전체 4대 중 연결되지 않은 호스트 0대입니다.")
        self.assertEqual(shown(got), [])

    def test_the_connected_ones(self):
        for q in ("연결된 호스트만 보여줘", "연결 끊긴 호스트 빼고 보여줘"):
            with self.subTest(q):
                got = ask(q)
                self.assertEqual(got["headline"], "전체 4대 중 연결된 호스트 2대입니다.")
                self.assertEqual(shown(got), ["esx08", "esx10"])

    def test_the_rest_goes_on_with_the_same_hosts(self):
        got = ask("연결 끊긴 호스트 있어?", limit=1, then=("나머지 보여줘",))
        self.assertEqual(shown(got), ["esx11"])
        self.assertIn("전체 4대 중 연결되지 않은 호스트 2대의 2번째를 표시합니다.", got["headline"])

    def test_none_is_the_end_of_the_list(self):
        # QA of #1174, H1: after a list of two answers back, "나머지" under "0대" went on with that one. The usual answer is none.
        nothing = "이어서 보여줄 내용이 없습니다"
        up = ("CONNECTED",) * 4
        for first in ("VM 목록 보여줘", "VM Tools 상태"):
            for none in ("연결 끊긴 호스트 있어?", "전원 꺼진 호스트 있어?", "유지보수 모드인 호스트 있어?", "여유 공간 1% 미만 데이터스토어"):
                with self.subTest(none, after=first):
                    got = ask(first, states=up, then=(none, "나머지 보여줘"))
                    self.assertIn(nothing, str(got))
                    self.assertNotIn("번째", str(got))
            # A list shown whole ends it too, and a cut one goes on.
            with self.subTest("a whole list", after=first):
                self.assertIn(nothing, str(ask(first, then=("호스트 연결 상태 보여줘", "나머지 보여줘"))))
            with self.subTest("itself", after=first):
                self.assertIn("188대 중 16~30번째", str(ask(first, then=("나머지 보여줘",))["headline"]))
        # Asked again after it, the list starts over and goes on.
        self.assertIn("188대 중 16~30번째", str(ask("VM 목록 보여줘", states=up, then=("연결 끊긴 호스트 있어?", "VM 목록 보여줘", "나머지 보여줘"))["headline"]))

    def test_one_objects_record_is_no_empty_list(self):
        async def run():
            service = D.build(4000)
            await service.query(request="VM 목록 보여줘", limit=15)
            got = await service.invoke_api("get_api_vcenter_vm_vm", path_params={"vm": "vm-1001"}, request="bvx-testvm01 정보")
            self.assertTrue(got["ok"])
            return service.turns.recall_rest_page().get("shown")
        self.assertEqual(asyncio.run(run()), 15)

    def test_a_condition_with_more_in_it_is_said_not_to_be_applied(self):
        for q in ("어제 연결 끊긴 호스트 있어?", "연결 끊긴 적 있는 호스트", "연결 끊긴 호스트 전원 상태"):
            with self.subTest(q):
                got = ask(q)
                self.assertEqual(len(shown(got)), 4)
                self.assertTrue(got["headline"].endswith(H.UNFILTERED), got["headline"])
        self.assertTrue(ask("esx08 말고 연결 끊긴 호스트")["headline"].endswith("빼지 못한 이름: esx08."))      # those that are off, and esx08 among them if it is
        for q in ("호스트 연결 상태 보여줘", "데이터스토어에 연결된 호스트", "NIC 연결 끊긴 호스트 있어?", "연결 끊긴 호스트 있어?"):
            with self.subTest(q, said="nothing"):
                self.assertNotIn(H.UNFILTERED, str(ask(q).get("headline")))

    def test_that_line_takes_no_answer_over_the_cap(self):
        said = 0
        for cap in range(300, 1300, 50):
            with self.subTest(cap=cap):
                got = ask("어제 연결 끊긴 호스트 있어?", cap=cap)
                if H.UNFILTERED in str(got.get("headline")):
                    said += 1
                    self.assertLessEqual(wire_len(got), cap)
        self.assertGreater(said, 5)

    def test_rows_with_no_state_are_left(self):
        rows = [{"name": "a"}, {"name": "b", "connection_state": ""}]
        self.assertEqual(H.keep(rows, "연결 끊긴 호스트 있어?"), (rows, ""))
        # One with none beside others that have it is not known to be connected.
        rows = [{"name": "a", "connection_state": "CONNECTED"}, {"name": "b", "connection_state": ""}]
        self.assertEqual(H.keep(rows, "연결 끊긴 호스트 있어?"), (rows[1:], "연결되지 않은 호스트"))
        self.assertEqual(H.keep({"error": 1}, "연결 끊긴 호스트 있어?"), ({"error": 1}, ""))

    def test_the_general_host_table_keeps_its_own(self):
        for q in ("호스트 목록 보여줘", "ESXi 호스트 정보", "호스트 연결 정보 목록"):
            self.assertTrue(host_info.asks_host_info(q), q)
        for q in ("연결되지 않은 호스트 목록", "연결된 호스트 목록"):
            self.assertFalse(host_info.asks_host_info(q), q)


class TestTheStateLeftOut(unittest.TestCase):
    ROWS = [{"name": "in", "power_state": "poweredOn", "maintenance_mode": True},
            {"name": "up", "power_state": "poweredOn", "maintenance_mode": False},
            {"name": "sb", "power_state": "standBy", "maintenance_mode": False}]

    def test_maintenance_and_standby(self):
        for want, sentences in (
                (["in"], ("유지보수 모드인 호스트 있어?", "유지보수 모드 호스트 말고도 있어?", "esx08 빼고 유지보수 모드인 호스트", "유지보수 모드가 아닌지 확인해줘",
                          "hosts in maintenance mode", "유지보수 모드 호스트 빼도 돼?", "유지보수 모드 호스트 제외됐어?", "유지보수 모드 호스트 빼내도 되나",
                          # QA of #1174, H2: the ones still in it, and any negation that is none of the finished forms.
                          "유지보수 모드 해제 안 된 호스트 있어?", "유지보수 모드 해제되지 않은 호스트", "아직 유지보수 모드 해제 못 한 호스트", "유지보수 모드 해제해야 하는 호스트",
                          "유지보수 모드에서 안 나온 호스트 있어?", "유지보수 모드 호스트 있지 않아?", "유지보수 모드인데 연결 안 끊긴 호스트", "유지보수 모드 해제 대상 호스트",
                          "유지보수 모드 해제된 적 없는 호스트", "유지보수 모드 해제된 호스트 말고", "유지보수 모드 아닌 호스트 빼고 보여줘", "유지보수 모드 나온 호스트")),
                (["up", "sb"], ("유지보수 모드 아닌 호스트", "유지보수 모드가 아닌 호스트 보여줘", "유지보수 모드인 호스트 빼고 보여줘", "유지보수 중인 호스트들은 제외하고 보여줘",
                                "유지보수 모드에 안 들어간 호스트", "유지보수 모드 호스트 말고 보여줘", "유지보수 모드 호스트 제외",
                                "유지보수 모드 호스트 빼 주세요", "유지보수 모드에 있지 않은 호스트", "유지보수 모드 해제된 호스트", "유지보수 모드에서 나온 호스트", "유지보수 모드에서 빠져나온 호스트",
                                "유지보수 모드가 아니고 켜져 있는 호스트", "유지보수 모드에 들어가 있지 않은 호스트", "유지보수 모드로 안 들어간 호스트", "유지보수 모드 안 된 호스트", "hosts not in maintenance mode", "hosts except those in maintenance")),
                # Two states in one sentence, each read by itself (#1174 Codex P2).
                (["sb"], ("유지보수 모드가 아닌 대기 모드 호스트 보여줘", "show hosts in standby mode excluding hosts in maintenance",
                          "대기 모드 호스트 중 유지보수 모드인 호스트 빼고", "대기 모드 호스트 보여줘, 유지보수 중인 건 제외하고",
                          "유지보수 모드가 아니고 대기 모드인 호스트", "유지보수 모드에 있지 않은 대기 모드 호스트")),
                (["in"], ("대기 모드가 아닌 유지보수 모드 호스트", "hosts in maintenance except standby hosts")),
                # Side by side under one word (QA of #1174, P3): both left out, or both asked for.
                (["up"], ("유지보수 모드도 아니고 대기 모드도 아닌 호스트", "유지보수 모드 아닌 호스트에서 대기 모드 호스트 빼고",
                          "유지보수 모드도 대기 모드도 아닌 호스트", "대기 모드도 유지보수 모드도 아닌 호스트", "유지보수 모드와 대기 모드 호스트 빼고 보여줘", "유지보수 모드 호스트와 대기 모드 호스트 빼고",
                          "유지보수 모드나 대기 모드가 아닌 호스트", "유지보수 모드 및 대기 모드 제외", "대기 모드랑 유지보수 모드인 호스트는 제외하고",
                          "hosts not in maintenance and standby", "hosts not in maintenance or standby mode", "hosts except maintenance and standby hosts")),
                ([], ("유지보수 모드이면서 대기 모드인 호스트", "유지보수 모드면서 대기 모드인 호스트", "hosts in maintenance and standby", "hosts in both maintenance mode and standby mode",
                      "유지보수 모드이고 대기 모드인 호스트 있어?", "점검 중이면서 대기 상태인 호스트")),
                (["in", "sb"], ("유지보수 모드나 대기 모드인 호스트", "대기 모드 호스트랑 유지보수 모드 호스트 보여줘", "유지보수 모드이거나 대기 모드인 호스트",
                                "유지보수 모드와 대기 모드 호스트 빼도 돼?", "show maintenance and standby hosts", "hosts in maintenance and hosts in standby", "hosts in maintenance or standby")),
                (["in"], ("유지보수 모드이고 대기 모드 아닌 호스트", "유지보수 모드이면서 대기 모드가 아닌 호스트", "유지보수 모드, 대기 모드 아닌 호스트",
                          "유지보수 모드이나 대기 모드가 아닌 호스트")),
                # #1178 Codex P2: one of the two left out in a clause of its own.
                (["sb"], ("유지보수 모드와 대기 모드 호스트 보여줘, 유지보수 모드 제외하고", "대기 모드와 유지보수 모드 호스트 보여줘, 유지보수 모드는 빼고")),
                (["in"], ("유지보수 모드와 대기 모드 호스트 보여줘, 대기 모드는 빼고",)),
                (["sb"], ("hosts not in maintenance but in standby", "유지보수 모드 호스트 말고 대기 모드 호스트")),
                (["sb"], ("대기 모드 호스트",)), (["in", "up"], ("대기 모드 아닌 호스트", "대기 모드인 호스트 빼고")),
                (["in", "up", "sb"], ("호스트 전원 상태", "유지보수 모드와 대기 모드 호스트 빼지 말고 보여줘", "유지보수 모드이면서 대기 모드인 호스트 빼지 말고 보여줘",
                                      "유지보수 모드이면서 대기 모드인 호스트 빼고 보여줘", "유지보수 모드 호스트도 빼지 말고 보여줘", "유지보수 모드인 호스트 제외하지 말고", "유지보수 중인 호스트 제외 없이 전부",
                                      "do not exclude hosts in maintenance"))):
            for q in sentences:
                with self.subTest(q):
                    self.assertEqual([r["name"] for r in vim_client._host_state_refine(self.ROWS, q)], want)
        both = {"name": "both", "power_state": "standBy", "maintenance_mode": True}
        for q, want in (("유지보수 모드이면서 대기 모드인 호스트", ["both"]), ("hosts in maintenance and standby", ["both"]),
                        ("유지보수 모드이면서 대기 모드인 호스트 빼고", ["in", "up", "sb"]), ("유지보수 모드이면서 대기 모드인 호스트 말고도", ["both"]),
                        ("유지보수 모드이고 대기 모드 호스트 빼고", ["in"]), ("유지보수 모드이면서 대기 모드가 아닌 호스트", ["in"]),
                        ("유지보수 모드이면서 대기 모드인 호스트 빼지 말고", ["in", "up", "sb", "both"]), ("유지보수 모드와 대기 모드 호스트 빼지 말고", ["in", "up", "sb", "both"])):
            with self.subTest(q, rows="with one in both"):
                self.assertEqual([r["name"] for r in vim_client._host_state_refine(self.ROWS + [both], q)], want)


class TestAModeThatWasNotRead(unittest.TestCase):
    """QA of the 12-28 gateway routes: a host whose maintenance mode vCenter gave no value for was counted as not in it ("전체 4대 중 0대")."""
    NOTE = "유지보수 모드인지 확인하지 못한 {}대는 넣지 않았습니다(값을 읽지 못함)."

    @staticmethod
    def ask(question, modes):
        service = D.build(8000)
        collect = service.vim.collect

        async def read(kind, properties):
            rows = [dict(r) for r in await collect(kind, properties)]
            if "runtime.inMaintenanceMode" in properties:
                for row, mode in zip(rows, modes):
                    row["runtime.inMaintenanceMode"] = mode
            return rows
        service.vim.collect = read
        return slim_result(asyncio.run(service.query(request=question, limit=15)))

    def test_the_first_line_says_how_many(self):
        for modes, q, line in (
                ((False, None, False, False), "유지보수 모드인 호스트 있어?", "전체 4대 중 0대가 해당합니다. " + self.NOTE.format(1)),
                ((True, None, None, False), "유지보수 모드 호스트 몇 대야?", "전체 4대 중 1대가 해당합니다. " + self.NOTE.format(2)),
                ((False, None, False, False), "유지보수 모드 아닌 호스트 보여줘", "전체 4대 중 3대가 해당합니다. " + self.NOTE.format(1)),
                ((None,) * 4, "hosts in maintenance mode", "전체 4대 중 0대가 해당합니다. " + self.NOTE.format(4)),
                # Every mode read, or a sentence the mode does not decide: as it was.
                ((False,) * 4, "유지보수 모드인 호스트 있어?", "전체 4대 중 0대가 해당합니다."),
                ((True, False, False, False), "유지보수 모드 아닌 호스트 보여줘", "전체 4대 중 3대가 해당합니다."),
                ((None,) * 4, "대기 모드 호스트 있어?", "전체 4대 중 0대가 해당합니다."),
                ((False, None, False, False), "호스트 전원 상태 보여줘", "호스트 4대를 표시합니다.")):
            with self.subTest(q=q, modes=modes):
                self.assertEqual(self.ask(q, modes)["headline"], line)

    def test_the_table_does_not_call_it_out_of_the_mode(self):
        rows = [r for r in self.ask("호스트 전원 상태 보여줘", (False, None, True, False))["data"]["table"].splitlines()[2:]]
        self.assertEqual([r.split("|")[4].strip() for r in rows], ["False", "", "True", "False"])

    def test_which_rows_the_mode_decides(self):
        rows = [{"name": "on", "power_state": "poweredOn", "maintenance_mode": None}, {"name": "sb", "power_state": "standBy", "maintenance_mode": None}]
        for q, kept, unsure in (("유지보수 모드이거나 대기 모드인 호스트", ["sb"], 1), ("유지보수 모드이면서 대기 모드인 호스트", [], 1), ("유지보수 모드와 대기 모드 호스트 빼고", [], 1),
                                ("유지보수 모드 호스트도 빼지 말고 보여줘", ["on", "sb"], 0), ("대기 모드 호스트", ["sb"], 0)):
            with self.subTest(q):
                self.assertEqual([r["name"] for r in vim_client._host_state_refine(rows, q)], kept)
                self.assertEqual(vim_client.host_state_unread(rows, q), self.NOTE.format(unsure) if unsure else "")
        self.assertEqual(vim_client._host_state_summary(rows)["maintenance_unread"], 2)
        self.assertNotIn("maintenance_unread", vim_client._host_state_summary([dict(r, maintenance_mode=False) for r in rows]))


if __name__ == "__main__":
    unittest.main()
