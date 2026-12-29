"""The list of problems as 159 has it (12-24): a hundred of them, 31 port-down events of one minute and two objects that keep reporting, every
object an id of nineteen digits. In the chat that table ended without an answer.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_names_1224
"""
import asyncio
import json
import re
import time
import unittest
import unittest.mock

import httpx
import test_ni as T
from ni_mcp import service as S
from ni_mcp import shorten

PORT = "NSXTLogicalPortOperationalStatusDownEvent"
UUID = "0f6c1c1e-8d1f-4b6e-9a57-2b1f0c9d7e55"


def lab(now):
    ents = {}

    def add(name, severity, at, kind, ident):
        ents[f"e{len(ents)}"] = {"name": name, "severity": severity, "archived": False, "event_time_epoch_ms": at * 1000, "anchor_entities": [{"entity_id": ident, "entity_type": kind}]}
    for i in (0, 240):
        add("NSXTSystemEvent", "CRITICAL", now - 4 * 86400 - i, "NSXTManager", "12475:800:6997413699840334145")
    for i in range(31):
        add(PORT, "CRITICAL", now - 55 * 86400, "LogicalPort", f"12475:801:{8000000000000005858 + i * 7919}")
    for i in range(60):
        add("NSXTSystemEvent", "WARNING", now - i * 1200, "NSXTManagementNode", "12475:863:6736550425229830642")
    return ents


def ask(question, name="", names=None, status=200, cap=2800, log=None):
    ents = lab(int(time.time()))
    log = log if log is not None else []

    def search(body):
        ids = [i for i, e in ents.items() if "CRITICAL" not in (body.get("filter") or "") or e["severity"] == "CRITICAL"]
        return ids, len(ids)
    inner = T.appliance([], search=search, ents=ents)

    def handle(req):
        if req.url.path == "/api/ni/entities/names":
            body = json.loads(req.content)
            log.append(body["entities"])
            if status != 200:
                return httpx.Response(status, json={"message": "Unrecognized entity"})
            return httpx.Response(200, json={"entities": [{"entity_id": x["entity_id"], "name": n} for x in body["entities"] for n in [(names or (lambda _i: ""))(x["entity_id"])] if n]})
        return inner.handler(req)
    config = T.Config(host="ni.example", user="u", password="pw", max_response_chars=cap)
    return T.run(S.NiService(config, T.NiClient(config, transport=httpx.MockTransport(handle))).query(question, name=name))


def rows_of(out):
    return [x for x in out["reply"].split("\n") if x.startswith("|")][2:]


class TestTheList(unittest.TestCase):
    def test_no_long_id_and_no_row_said_thirty_times(self):
        out = ask("NI 문제 보여줘")
        reply = out["reply"]
        self.assertIn("문제 이벤트 93건", reply.split("\n")[0])                              # the count is of the events, as before
        self.assertIn("대상 이름 못 읽음 93건", reply.split("\n")[0])
        self.assertNotRegex(reply, r"\d{8}")
        self.assertLessEqual(len(rows_of(out)), shorten.LIST_ROWS)
        self.assertRegex(reply, r"\| 심각 \| 논리 포트 운영 상태 다운 — 31건 \| 논리 포트 …\d{4}, …\d{4}, …\d{4} 외 28 \| OPEN \|")
        self.assertRegex(reply, r"\| 경고 \| NSX 시스템 이벤트 — \d+건 \| NSXTManagementNode …0642 \| OPEN \|")
        self.assertEqual(reply.count(PORT), 1)                                              # the code once, under the table
        self.assertLess(len(reply), 900)

    def test_a_long_list_of_different_ones_is_cut_and_says_so(self):
        rows = [{"name": f"Problem{i}Event", "severity": "경고", "status": "OPEN", "time": f"12-{i % 28 + 1:02d} 10:00 KST", "epoch": 1e9 + i * 86400, "object": f"host-{i}", "kinds": {}} for i in range(40)]
        self.assertEqual(len(shorten.table_rows(rows)), 40)
        svc = S.NiService(T.Config(host="h", user="u", password="p", max_response_chars=9000), None)
        text, shown = svc._fit("head", shorten.table_rows(rows), S.COLS["problem"], [], "건", {})
        self.assertEqual(shown, 15)
        self.assertIn("…40건 중 15건만 표에 보였습니다", text)

    def test_the_names_are_asked_for_in_one_request_and_shown(self):
        log = []
        out = ask("NI 문제 보여줘", names=lambda i: "nsx-mgr-01" if ":800:" in i else f"vm-{i[-3:]}/vm-{i[-3:]}.vmx@{UUID}" if ":801:" in i else "nsx-node-1", log=log)
        self.assertEqual(len(log), 1)
        self.assertEqual({tuple(sorted(x)) for x in log[0]}, {("entity_id", "time")})            # NameRequestParam: the id and the time, nothing else
        self.assertIn("| nsx-mgr-01 |", out["reply"])
        self.assertRegex(out["reply"], r"논리 포트 운영 상태 다운 — 31건 \| vm-\d{3}, vm-\d{3}, vm-\d{3} 외 28 \|")
        self.assertNotIn(UUID, out["reply"])
        self.assertNotIn("못 읽음", out["reply"])

    def test_a_name_that_was_read_cuts_and_is_left_out(self):
        def names(i):
            return "esx08" if ":863:" in i else f"web-01/web-01.vmx@{UUID}" if ":801:" in i else "nsx-mgr-01"
        for name in ("", "esx08"):
            self.assertEqual(ask("NI esx08 문제", name=name, names=names)["count"], 60)
        self.assertEqual(ask("NI web-01 문제", names=names)["count"], 31)                      # a VM's port is the VM's
        out = ask("NI esx08 빼고 문제", names=names)
        self.assertIn("대상 esx08 제외 — 뺀 것 60건", out["reply"])

    def test_some_names_or_a_refusal(self):
        log = []
        out = ask("NI 문제 보여줘", names=lambda i: "nsx-mgr-01" if ":800:" in i else "", log=log)
        self.assertIn("대상 이름 못 읽음 91건", out["reply"].split("\n")[0])
        self.assertEqual([len(x) for x in log], [33, 32])                                     # the rest once more, as of now
        self.assertEqual({tuple(x) for x in log[1]}, {("entity_id",)})
        out = ask("NI 문제 보여줘", status=400)
        self.assertIn("대상 이름을 묻는 호출을 장비가 받지 않았습니다", out["reply"])
        self.assertIn("Unrecognized entity", out["reply"])


class TestPartlyNamed(unittest.TestCase):
    def ask(self, question, objects, names_wait=0.0, fetch_wait=0.0, name="", down=False):
        now = int(time.time())
        ents = {f"e{i}": {"name": PORT, "severity": "WARNING", "archived": False, "event_time_epoch_ms": (now - i * 3600) * 1000,
                          "anchor_entities": [dict({"entity_id": f"12475:801:{10**18 + i * 10 + j}", "entity_type": "LogicalPort"}, **({"entity_name": n} if n else {}))
                                              for j, n in enumerate(of)]} for i, of in enumerate(objects)}
        inner = T.appliance([], search=lambda _b: (list(ents), len(ents)), ents=ents)

        async def handle(req):
            if req.url.path == "/api/ni/entities/names":
                if down:
                    raise httpx.ConnectError("no route")
                await asyncio.sleep(names_wait)
                return httpx.Response(200, json={"entities": []})
            if req.url.path == "/api/ni/entities/fetch":
                await asyncio.sleep(fetch_wait)
            return inner.handler(req)
        config = T.Config(host="ni.example", user="u", password="pw")
        return T.run(S.NiService(config, T.NiClient(config, transport=httpx.MockTransport(handle))).query(question, name=name))

    def test_every_problem_with_one_unnamed_object(self):
        both = [[f"esx0{i}", ""] for i in range(1, 5)]
        self.assertIn("4건이 있어 esx77 의 것이 빠져 있을 수 있습니다", self.ask("NI 문제", both, name="esx77")["reply"])
        self.assertIn("4건이 있어 esx01 이(가) 남아 있을 수 있습니다", self.ask("NI esx01 빼고 문제 보여줘", both)["reply"])
        self.assertNotIn("있을 수 있습니다", self.ask("NI esx01 빼고 문제 보여줘", [["esx01"], ["esx02"]])["reply"])

    def test_a_segment_is_found_by_its_whole_name(self):
        segs = [[f"seg-{i:08d}-1111-2222-3333-44445555666{i}"] for i in range(1, 6)]
        self.assertEqual(self.ask("NI 문제", segs, name=segs[0][0])["count"], 1)
        self.assertEqual(self.ask(f"NI {segs[0][0]} 빼고 문제 보여줘", segs)["count"], 4)

    def test_a_name_without_a_digit(self):
        # 159: "NI vcf_Avi-se-abcde 문제 있어?" gave all 105 and said nothing.
        objects = [["vcf_Avi-se-abcde"], ["prodweb"], ["web-01"], ["network"], ["edge"], ["결제서버"], ["gw-main.lab.example"], ["port-group"], ["tier-0"]]
        every = len(objects)
        for question, count, said in (
                ("NI vcf_Avi-se-abcde 문제 있어?", 1, "대상이 'vcf_Avi-se-abcde' 인 것만"), ("NI vcf_avi-se-abcde에 문제 있어?", 1, ""), ("NI vcf_Avi-se-abcde 빼고 문제 보여줘", every - 1, "뺀 것 1건"),
                ("show NI problems except vcf_Avi-se-abcde", every - 1, "뺀 것 1건"), ("NI vcf_Avi-se-abcde 랑 web-01 문제", 2, ""),
                ("NI vcf_Avi-se-abcde 때문에 느린데 문제 있어?", every, "vcf_Avi-se-abcde (으)로 거르지 않았습니다"),
                ("NI prodweb 문제 있어?", 1, "대상이 'prodweb' 인 것만"), ("NI PRODWEB 빼고 문제", every - 1, "뺀 것 1건"), ("NI 결제서버에 문제 있어?", 1, ""), ("NI 구결제서버 문제 있어?", every, ""),
                ("NI gw-main 문제", 1, ""), ("NI port-group 문제", 1, ""), ("NI tier-0 문제", 1, ""),
                ("NI network 문제 보여줘", every, ""), ("NI edge 문제 보여줘", every, ""), ("NI prod 문제 보여줘", every, "")):
            out = self.ask(question, objects)
            self.assertEqual(out["count"], count, question)
            self.assertIn(said, out["reply"])
        for word in ("db_main", "vcf-mgmt-cluster", "prod-db", "portal-db"):
            self.assertIn(f"읽은 문제의 대상에 '{word}' 은(는) 없습니다", self.ask(f"NI {word} 문제 있어?", objects)["reply"])
        for word in ("self-signed 인증서", "tier-1", "non-critical", "x-large edge", "end-to-end", "port-down", "BGP-neighbor", "VCF-Operations", "DNS-related", "up-to-date", "NSX-T", "top-10"):
            reply = self.ask(f"NI {word} 문제 보여줘", objects)["reply"]
            self.assertNotIn("없습니다 — 거르지", reply, word)
            self.assertNotIn("거르지 않았습니다", reply, word)

    def test_the_second_reading_of_the_sentence_asks_nothing(self):
        calls = []
        real = T.NiClient._call

        async def counted(client, method, path, *args, **kw):
            calls.append(path)
            return await real(client, method, path, *args, **kw)
        with unittest.mock.patch.object(T.NiClient, "_call", counted):
            self.ask("NI 문제 보여줘", [["prodweb"], [""]])
            plain, calls[:] = list(calls), []
            self.ask("NI prodweb 문제 있어?", [["prodweb"], [""]])
        self.assertEqual(calls, plain)

    def test_a_name_cut_in_the_middle(self):
        segs = [[f"seg-1a2{c}0000-1111-2222-3333-44445555000{i}"] for i, c in enumerate("bcd")] + [["seg-1a2b9999-1111-2222-3333-444455550000"]]
        for dots in ("…", "..."):
            cut = f"seg-1a2c{dots}0001"
            for question, name, count in (("NI 문제", cut, 1), (f"NI {cut} 문제", "", 1), (f"NI {cut} 문제", cut, 1), (f"NI {cut} 빼고 문제 보여줘", "", 3)):
                self.assertEqual(self.ask(question, segs, name=name)["count"], count, (question, name))
            out = self.ask("NI 문제", segs, name=f"seg-1a2b{dots}0000")
            self.assertEqual(out["count"], 2)
            self.assertIn("에 맞는 대상이 2개", out["reply"])
        for asked in ("seg-1a2c...0002", "seg-1a2c...", "...01"):
            self.assertFalse(S._names_match(asked, segs[1][0]), asked)

    def test_shown_counts_the_problems(self):
        out = self.ask("NI 문제 보여줘", [["esx01"]] * 7 + [["esx02"]])
        self.assertEqual((out["count"], out["shown"], len(rows_of(out))), (8, 8, 2))

    def test_the_time_is_for_the_whole_question(self):
        with unittest.mock.patch.object(S, "READ_SECONDS", 0):
            began = time.monotonic()
            out = self.ask("NI 문제 보여줘", [["esx01"], [""]], names_wait=8)
            self.assertIn("대상 이름을 묻는 호출에 장비가 답하지 않았습니다", out["reply"])
            self.assertEqual(out["count"], 2)
            self.assertEqual(self.ask("NI 문제 보여줘", [["esx01"]], fetch_wait=1.5)["count"], 1)                    # the first bodies are waited for
            self.assertLess(time.monotonic() - began, 6)
        self.assertIn("호출에 장비가 답하지 않았습니다", self.ask("NI 문제 보여줘", [[""]], down=True)["reply"])


class TestAllAreRead(unittest.TestCase):
    """159: "104건 중 30건만 읽었습니다", and "뺀 것 N건" of the 100 that were."""

    def ask(self, question, n, shape="bare", stuck=False, fail_from=None, log=None, wait=lambda _path, _body: 0):
        now = int(time.time())
        ents = {f"e{i}": {"name": PORT if i % 2 else "NSXTSystemEvent", "severity": "CRITICAL" if i % 4 == 3 else "WARNING", "archived": False, "event_time_epoch_ms": (now - 86400 * 9) * 1000,
                          "anchor_entities": [{"entity_id": f"12475:801:{10**18 + i}", "entity_type": "LogicalPort", "entity_name": f"vm-{i}"}]} for i in range(n)}
        log = log if log is not None else []
        inner = T.appliance([], ents=ents, fetch_shape="bare")

        async def handle(req):
            body = json.loads(req.content or b"{}")
            log.append((req.url.path, body))
            await asyncio.sleep(wait(req.url.path, body))
            if req.url.path == "/api/ni/search":
                ids = [i for i, e in ents.items() if "CRITICAL" not in (body.get("filter") or "") or e["severity"] == "CRITICAL"]
                at = int(body.get("cursor") or 0)
                if fail_from is not None and at >= fail_from:
                    return httpx.Response(500, json={"message": "busy"})
                return httpx.Response(200, json={"results": [{"entity_id": i, "entity_type": "ProblemEvent", "time": now} for i in ids[at:at + 100]], "total_count": len(ids),
                                                 "cursor": "100" if stuck else str(at + 100) if at + 100 < len(ids) else ""})
            if req.url.path == "/api/ni/entities/problems/fetch" and shape == "bulk":
                return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity": ents[x["entity_id"]]} for x in body["entity_ids"]]})
            return inner.handler(req)
        config = T.Config(host="ni.example", user="u", password="pw")
        return T.run(S.NiService(config, T.NiClient(config, transport=httpx.MockTransport(handle))).query(question))

    def test_page_after_page(self):
        for shape in ("bulk", "bare"):
            log = []
            out = self.ask("NI 문제 보여줘", 320, shape, log=log)
            self.assertNotIn("만 읽었습니다", out["reply"], shape)
            self.assertEqual((out["count"], out["read"]), (320, 320), shape)
            # Read one by one, the critical ones are searched as well: they come first if the time runs out.
            self.assertEqual([(b.get("cursor"), "CRITICAL" in b["filter"]) for p, b in log if p == "/api/ni/search"],
                             [(None, False), ("100", False), ("200", False), ("300", False)] + ([(None, True)] if shape == "bare" else []), shape)
        self.assertEqual({x["entity_type"] for p, b in log if p.endswith("problems/fetch") for x in b["entity_ids"]}, {"ProblemEvent"})
        out = self.ask("NI 심각한 거 빼고 문제 보여줘", 320)
        self.assertIn("심각 제외 — 뺀 것 80건", out["reply"])
        self.assertEqual(out["count"], 240)

    def test_what_is_left_is_said(self):
        out = self.ask("NI 심각한 거 빼고 문제 보여줘", 640, "bulk")
        self.assertIn("전체 640건 중 500건만 읽었습니다", out["reply"])
        self.assertIn("전체 320건 중 100건만 읽었습니다", self.ask("NI 포트 다운 문제", 320, "bulk", fail_from=100)["reply"])       # what was read stands
        log = []
        self.assertIn("전체 320건 중 200건만 읽었습니다", self.ask("NI 포트 다운 문제", 320, "bulk", stuck=True, log=log)["reply"])
        self.assertLessEqual(len([1 for p, _b in log if p == "/api/ni/search"]), 3)
        with unittest.mock.patch.object(S, "READ_SECONDS", 0):
            self.assertIn("전체 320건 중 8건만 읽었습니다", self.ask("NI 포트 다운 문제", 320)["reply"])


    def test_slow_pages_leave_time_for_the_bodies(self):
        # Six hundred problems, every call three seconds of twenty (here a tenth): the pages took it all and the answer was "조회 실패".
        def lean(until, call):
            return asyncio.wait_for(call, None if until is None else max(0.1, until - time.monotonic()))

        async def by(until, call):
            try:
                return await lean(until, call)
            except asyncio.TimeoutError as exc:
                raise S.NiError("time", "x") from exc
        with unittest.mock.patch.multiple(S, READ_SECONDS=2.0, _by=by):
            out = self.ask("NI 문제 보여줘", 600, "bulk", wait=lambda path, _b: 0 if "auth" in path else 0.3)
            self.assertNotIn("error", out)
            self.assertGreaterEqual(out["read"], 100)
            self.assertIn(f"전체 600건 중 {out['read']}건만 읽었습니다", out["reply"])

    def test_a_part_that_does_not_come_leaves_the_others(self):
        with unittest.mock.patch.object(S, "READ_SECONDS", 1.0):
            out = self.ask("NI 문제 보여줘", 320, "bulk", wait=lambda path, b: 3 if path.endswith("problems/fetch") and b["entity_ids"][0]["entity_id"] == "e200" else 0)
        self.assertEqual(out["read"], 220)
        self.assertIn("전체 320건 중 220건만 읽었습니다 — 읽지 못한 것 가운데 심각한 것이 있을 수 있습니다", out["reply"])


class TestTheClock(unittest.TestCase):
    def test_the_table_is_in_the_zone_of_the_periods(self):
        # 159 runs on UTC: "12-20 00:04 UTC" beside "오늘(KST)".
        with unittest.mock.patch.dict("os.environ", {"TZ": "UTC"}):
            time.tzset()
            self.addCleanup(time.tzset)
            self.assertEqual(S._when(1797552240000), "12-18 09:04 KST")
            with unittest.mock.patch.dict("os.environ", {"NI_TZ": "UTC"}):
                self.assertEqual(S._when(1797552240000), "12-18 00:04 UTC")


class TestWords(unittest.TestCase):
    def test_the_vm_of_a_port(self):
        for name, vm in ((f"web-01/web-01.vmx@{UUID}", "web-01"), (f"vcf_Avi-se-abcde.vmx@{UUID}", "vcf_Avi-se-abcde"), ("vcf_Avi-se-abcde.vmx", "vcf_Avi-se-abcde"),
                         (f"seg-{UUID}", f"seg-{UUID}"), ("web-01/renamed.vmx", "web-01"), ("ks-nsx9-mgr.rainbow.lab", "ks-nsx9-mgr.rainbow.lab"), ("seg/a", "seg/a")):
            self.assertEqual(shorten.object_name(name), vm)

    def test_the_id_of_a_segment_is_part_of_its_name(self):
        row = {"name": PORT, "severity": "심각", "status": "OPEN", "time": "10-30 18:17 UTC", "epoch": 1.0, "kinds": {}}
        # Whole in the table: what is shown there is what the next question sends as the name.
        two = [dict(row, object=o) for o in (f"seg-{UUID}", "a-very-long-virtual-machine-name-for-production-billing-01")]
        self.assertEqual([r["object"] for r in shorten.table_rows(two)], [r["object"] for r in two])
        many = shorten.table_rows([dict(row, object=f"seg-{i}{UUID}") for i in range(4)])
        self.assertEqual(many[0]["object"], f"seg-0{UUID}, seg-1{UUID} 외 2")

    def test_two_codes_two_words_and_every_code_said(self):
        self.assertEqual(shorten.event_in_words("NSXTLogicalPortAdminStatusDownEvent"), "논리 포트 관리 상태 다운")
        said = shorten.codes([{"code": c} for c in ("BGPNeighborDownEvent", "NSXTBGPNeighborDownEvent", "BGPNeighborDownEvent")])
        self.assertTrue(said.endswith("BGPNeighborDownEvent·NSXTBGPNeighborDownEvent"), said)

    def test_more_than_a_year_has_the_year(self):
        row = {"name": PORT, "severity": "심각", "status": "OPEN", "object": "a", "kinds": {}}
        at = lambda epoch: dict(row, time=S._when(epoch), epoch=float(epoch), year=S._year(epoch))
        with unittest.mock.patch.dict("os.environ", {"NI_TZ": "UTC"}):
            old, mid, new = at(1700000000), at(1720000000), at(1766000000)
            self.assertEqual(shorten.table_rows([new, mid, old])[0]["time"], "2023-11-14 22:13~2025-12-17 19:33 UTC")
            self.assertNotIn("2024", shorten.table_rows([mid, mid, at(1721000000)])[0]["time"])

    def test_a_code_that_is_not_known_stays(self):
        self.assertEqual(shorten.event_in_words(PORT), "논리 포트 운영 상태 다운")
        for code in ("NSXTComputeManagerLostEvent", "Host Connectivity Lost"):
            self.assertEqual(shorten.event_in_words(code), code)

    def test_two_alike_stay_two_rows(self):
        row = {"name": PORT, "severity": "심각", "status": "OPEN", "time": "10-30 18:17 UTC", "epoch": 1.0, "object": "a", "kinds": {}}
        self.assertEqual(len(shorten.table_rows([row, dict(row, object="b")])), 2)
        self.assertEqual(len(shorten.table_rows([row, dict(row, object="b"), dict(row, object="c")])), 1)
        self.assertEqual(len(shorten.table_rows([row, dict(row, object="b"), dict(row, object="c", severity="경고")])), 3)
        self.assertFalse(re.search(r"외 \d", shorten.table_rows([row, dict(row, object="b"), dict(row, object="c")])[0]["object"]))


if __name__ == "__main__":
    unittest.main()
