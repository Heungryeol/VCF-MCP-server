"""업타임의 추이를 묻는 것이 확실한 문장만 지금 값으로 답하고, 나머지는 전의 답 그대로인가(#1192·#1228, 12-28).
Only a sentence that is surely an uptime trend alone gets the uptime now; any other keeps the answer it had, and no answer is of another object than the one said (#1192, #1228)."""
import asyncio
import time
import unittest
from unittest import mock

import test_scope_trend as T
import test_uptime_allow_r8_1131 as C
from product_mcp import paging, server, uptime

NOW = "업타임은 추이로 보여 주지 않습니다"


class Lab(C.CorpusLab):
    """The corpus lab, and an Operations that answers a lookup by name."""
    down = False

    def __init__(self, *a):
        super().__init__(*a)
        for kind, rid, name in (("VirtualMachine", "x5", "web-vm-01 [2026-12-01]"), ("VirtualMachine", "x6", "bvx-testvm01")):
            row = T.res(rid, name, kind)
            self.kinds.setdefault(kind, []).append(row)
            self.vms["h1"].append(row)
            self.SECONDS = dict(self.SECONDS, **{rid: 86400 * 2.0})

    async def send(self, prepared):
        q = prepared.query or {}
        if str(prepared.url).split("?")[0].endswith("/resources") and q.get("name"):
            if self.down:
                return 503, {"message": "down"}, {}
            names = q["name"] if isinstance(q["name"], list) else [q["name"]]
            kinds = q.get("resourceKind")
            kinds = [kinds] if isinstance(kinds, str) else kinds
            rows = [r for k, v in self.kinds.items() if not kinds or k in kinds for r in v if any(n.lower() in r["resourceKey"]["name"].lower() for n in names)]
            return 200, {"resourceList": rows, "pageInfo": {"totalCount": len(rows)}}, {}
        return await super().send(prepared)


def service(down=False):
    if not C._INDEX:
        C.ask("호스트 업타임")
    paging.clear()
    lab = Lab()
    lab.down = down
    return C.ToolService(C.Config(api_host="ops", api_user="u", api_password="p"), C._INDEX[0], lab)


def ask(q, name="", down=False):
    out = asyncio.run(service(down).query(request=q, name=name)) or {}
    return str(out.get("reply") or out.get("suggested_reply") or out.get("detail") or out)


def as_before(q, name=""):
    with mock.patch.object(uptime, "trend_alone", lambda *a, **k: None):
        return ask(q, name)


class TestTheUptimeNow(unittest.TestCase):
    def test_of_the_one_object_said(self):
        for q in ("esx08 업타임 추이", "ESX08 업타임 추이 보여줘", "esx08.rainbow.lab 가동 시간 추세", "esx08 호스트 업타임 지난 7일 추이", "esx08 업타임 추이 그래프로", "trend of esx08 uptime", "esx08 업타임 변화"):
            said = ask(q)
            self.assertTrue(said.startswith(NOW), (q, said[:120]))
            self.assertIn("호스트 1개의 System Uptime", said, q)
            self.assertIn("| esx08.rainbow.lab |", said, q)
            self.assertNotIn("esx09", said, q)
        self.assertIn("| bvx-testvm01 |", ask("bvx-testvm01 업타임 추이"))

    def test_with_the_name_argument(self):
        for name, own in (("esx08", "esx08.rainbow.lab"), ("bvx-testvm01", "bvx-testvm01")):
            for q in ("업타임 추이", f"{name} 업타임 추이", "간밤 업타임 추이"):
                said = ask(q, name)
                self.assertTrue(said.startswith(NOW) and f"| {own} |" in said and "1개의" in said, (q, name, said[:160]))
        self.assertNotIn(NOW, ask("esx09 업타임 추이", "esx08"))                      # two names, and which one is meant is not known

    def test_a_time_that_is_not_used_is_said(self):
        for q, words in (("간밤 esx08 업타임 추이", "간밤"), ("어젯밤 2시 esx08 업타임 추이", "어젯밤 2시"), ("월요일에 esx08 업타임 추이", "월요일"), ("어제 9시부터 18시까지 호스트 업타임 추이", "어제 9시부터 18시까지"),
                         ("지난 7일 업무시간 외(18시~9시) esx08 업타임 추이", "지난 7일 업무시간 외(18시~9시)"), ("올해 호스트 업타임 추이", "올해")):
            said = ask(q)
            self.assertTrue(said.startswith(NOW), (q, said[:160]))
            self.assertIn(f"'{words}' 은(는) 쓰지 않았습니다(time not applied)", said, q)
        self.assertIn("'지난 7일' 기간은 쓰지 않음", ask("지난 7일 esx08 업타임 추이"))
        self.assertNotIn("time not applied", ask("지난 7일 esx08 업타임 추이"))

    def test_the_metric_tool_says_it_too(self):
        async def call(**args):
            from fastmcp import Client
            svc = service()
            async with Client(server.build_server(svc.config, svc.index, svc.client)) as client:
                got = await client.call_tool("ops_get_metric", args, raise_on_error=False)
            return "".join(getattr(part, "text", "") for part in got.content)
        for args in ({"name": "esx08", "request": "업타임 추이"}, {"name": "esx08", "metric": "uptime", "request": "esx08 업타임 추이"}, {"request": "esx08 업타임 추이"}):
            self.assertIn(NOW, asyncio.run(call(**args)), args)
        self.assertNotIn(NOW, asyncio.run(call(name="esx08", metric="CPU usage", request="업타임 추이")))


class TestWhatIsAnsweredAsItWas(unittest.TestCase):
    def test_a_sentence_that_says_more(self):
        """The object was dropped and every host's table given for "esxi01 업타임 추이 표로" and the like."""
        for q in ("esxi01 업타임 추이 표로", "esx08 esx09 업타임 추이", "esx08 말고 업타임 추이", "esx08 업타임 추이 어제보다 높아?", "호스트 월요일 대비 화요일 업타임 추이", "호스트 업타임 추이 왜 줄었어?", "호스트 업타임 추이 상위 3개", "업타임 추이", "간밤 esx08 업타임 지난 7일 추이", "어제 오늘 호스트 업타임 추이",
                  "이 호스트 업타임 추이", "그 VM 업타임 추이", "1번 호스트 업타임 추이", "업타임 긴 호스트 트래픽 추이", "호스트 업타임이랑 알림 추이", "간밤 2시 배포 이후 esx08 업타임 추이", "ESXi-8.0 업타임"):
            self.assertNotIn(NOW, ask(q), q)
            self.assertEqual(ask(q), as_before(q), q)
            if "추이" in q:
                self.assertIsNone(uptime.trend_alone(q), q)

    def test_a_long_sentence_is_read_in_time(self):
        for piece in ("업타임 ", "업타임 추이 ", "지난 7일 ", " ", "esx08 ", "이 ", "간밤 "):
            began = time.perf_counter()
            uptime.trend_alone("업타임 추이 " + piece * (4000 // len(piece)) + "쀍")
            self.assertLess(time.perf_counter() - began, 1.0, piece)

    def test_an_object_the_table_is_not_narrowed_to(self):
        """A cluster, a VM with a tag, a VM said to be a host, and a name that is a host's and a VM's."""
        for q in ("ks-mgmt-cl01 호스트 업타임 추이", "ks-mgmt-cl01 업타임 추이", "web-vm-01 업타임 추이", "prod-db 호스트 업타임 추이", "esx10 업타임 추이", "esxi01 호스트 업타임 추이"):
            self.assertNotIn("System Uptime", ask(q), q)
            self.assertEqual(ask(q), as_before(q), q)


class TestANameThatIsNotThere(unittest.TestCase):
    def test_absent_and_not_read_are_two_things(self):
        for q in ("esxi01 업타임", "esxi01 업타임 추이", "간밤 esxi01 업타임 추이"):
            self.assertIn("'esxi01' 이름의 객체가 Operations 에 없습니다", ask(q), q)
            self.assertIn("조회가 실패했습니다(lookup failed) -- 없다는 뜻이 아니라", ask(q, down=True), q)
        self.assertIn("조회가 실패했습니다(lookup failed)", ask("esx08 업타임 추이", down=True))

    def test_a_word_with_no_digit_may_be_no_name(self):
        """"vm-list 업타임" was told that there is no object called "vm-list"."""
        for q, all_of in (("esxi-hosts 업타임", "호스트 업타임"), ("vm-list 업타임", "VM 업타임"), ("linux-vm 업타임", "VM 업타임")):
            self.assertEqual(ask(q), ask(all_of), q)
            self.assertEqual(ask(q, down=True), ask(all_of), q)
            self.assertNotIn("이름의 객체가 Operations 에 없습니다", ask(q.replace("업타임", "업타임 추이")), q)
        self.assertIn("| prod-db |", ask("prod-db 업타임"))                         # one that is there is answered, digit or none
        self.assertIn("1개의 System Uptime", ask("prod-db 업타임"))
        self.assertIn("'without-vm01' 이름의 객체가 Operations 에 없습니다", ask("without-vm01 업타임"))

    def test_a_host_registered_by_its_address_is_asked_for_by_all_of_it(self):
        svc, asked = service(), []

        async def invoke(op, query=None, **_kw):
            asked.append(query["name"][0])
            return {"ok": True, "data": [{"name": "10.10.20.8", "kind": "HostSystem"}]}
        svc.invoke_api = invoke
        self.assertEqual(asyncio.run(svc._name_held("10.10.10.8")), "absent")               # "10" is the first label of neither
        self.assertEqual(asked, ["10.10.10.8"])

    def test_an_object_with_no_uptime_is_not_given_its_cpu(self):
        async def nothing(*_a, **_k):
            return None
        svc = service()
        svc._catalog_query = nothing
        out = asyncio.run(svc.query(request="esx08 업타임 추이")) or {}
        self.assertEqual(out.get("error"), "no_match")
        self.assertNotIn("CPU", str(out))

    def test_a_shortened_name_is_answered_with_the_names_like_it(self):
        # QA of #1249: "ks-long-vm04" of the VM "ks-long-vm04-prod" ended in "no such object", where the answer before named the closest.
        def lab():
            svc = service()
            svc.client.kinds.setdefault("VirtualMachine", []).append(T.res("x7", "ks-long-vm04-prod", "VirtualMachine"))
            return svc
        for q in ("ks-long-vm04 업타임 추이", "vm04 업타임", "long-vm04 업타임"):
            with self.subTest(q=q):
                out = asyncio.run(lab().query(request=q)) or {}
                self.assertIn("ks-long-vm04-prod", str(out.get("reply") or out.get("suggested_reply") or out))
        self.assertNotIn("closest", ask("without-vm77 업타임"))
        self.assertIn("없습니다(not found)", ask("without-vm77 업타임"))           # part of no name: absent, as decided in #1179

    def test_a_name_of_a_host_and_a_vm_is_asked_back_by_the_metric_tool_too(self):
        # The same QA: ops_get_metric fell through to the catalog and gave the VM's uptime for the host's name, unsaid.
        from fastmcp import Client

        async def call(**args):
            svc = service()
            async with Client(server.build_server(svc.config, svc.index, svc.client)) as c:
                got = await c.call_tool("ops_get_metric", args, raise_on_error=False)
            return "".join(getattr(p, "text", "") for p in got.content)
        said = asyncio.run(call(name="esx10", request="esx10 업타임 추이"))
        self.assertIn("esx10.rainbow.lab", said)
        self.assertIn("골라 주세요", said)
        # Round 2: with the metric field saying uptime, the way before was the CPU trend.
        self.assertNotIn("CPU", asyncio.run(call(name="web-vm-01", request="web-vm-01 업타임 추이", metric="uptime")))


if __name__ == "__main__":
    unittest.main()
