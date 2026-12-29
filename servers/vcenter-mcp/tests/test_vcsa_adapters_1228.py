"""The appliance's own NIC (158, 2026-12-28, sweep question 423): "VCSA 네트워크 어댑터 상태" listed the 36 port groups."""
from __future__ import annotations

import asyncio
import unittest

import demo_dryrun
from vcenter_mcp import vcsa
from vcenter_mcp.tools import slim_result, wire_len

NIC0 = {"name": "nic0", "status": "up", "mac": "00:0c:29:94:bb:5a",
        "ipv4": {"address": "192.168.1.8", "configurable": True, "default_gateway": "192.168.1.1", "mode": "STATIC", "prefix": 24}}


class Client:
    def __init__(self, inner, answer):
        self.inner, self.answer, self.read = inner, answer, 0

    async def send(self, prepared):
        if prepared.url.endswith(vcsa.ADAPTERS):
            self.read += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return (*self.answer, {})
        return await self.inner.send(prepared)


def ask(q, answer=(200, [NIC0]), cap=2000, **more):
    svc = demo_dryrun.build(cap=cap)
    svc.vcsa.client = Client(svc.vcsa.client, answer)
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **more))), svc.vcsa.client


class TestAdapters(unittest.TestCase):

    def test_its_own_adapters_are_read(self):
        for q in ("VCSA 네트워크 어댑터 상태", "vCenter 어플라이언스 NIC 상태", "vCenter 서버의 네트워크 인터페이스 정보 보여줘", "vcsa nic status",
                  "vCenter 서버 네트워크카드 상태 확인해줘"):
            with self.subTest(q):
                out, client = ask(q)
                self.assertEqual(client.read, 1)
                self.assertTrue(out["reply"].startswith("vCenter 어플라이언스 네트워크 어댑터 1개 — 연결됨 1."), out)
                self.assertIn("| nic0 | 연결됨 | 192.168.1.8/24 | 192.168.1.1 | STATIC | 00:0c:29:94:bb:5a |", out["reply"])
        self.assertLessEqual(wire_len(ask("VCSA 네트워크 어댑터 상태", cap=1000)[0]), 1000)

    def test_one_that_is_down_or_not_said_is_not_up(self):
        out, _ = ask("VCSA 네트워크 어댑터 상태", (200, [NIC0, {"name": "nic1", "status": "down"}, {"name": "nic2"}]))
        self.assertTrue(out["reply"].startswith("vCenter 어플라이언스 네트워크 어댑터 3개 — 연결됨 1, ❗ nic1 끊김, nic2 읽지 못함."), out)

    def test_not_read_is_said_and_no_list_stands_in(self):
        for answer, why in (((403, {}), "HTTP 403"), ((404, {}), "HTTP 404"), ((200, {"x": 1}), "응답 형식"), ((200, []), "응답 형식"),
                            (TimeoutError(), "TimeoutError")):
            with self.subTest(why):
                out, _ = ask("VCSA 네트워크 어댑터 상태", answer)
                self.assertEqual(out["error"], "query_failed")
                self.assertIn(why, out["suggested_reply"])
                self.assertNotIn("table", str(out.get("data")))

    def test_every_other_sentence_goes_where_it_went(self):
        for q in ("VCSA 네트워크 어댑터 교체 방법", "VCSA 네트워크 어댑터 상태 이상 원인", "vCenter NIC 상태", "vCenter 네트워크 어댑터 상태",
                  "vCenter NIC 오류 있어?", "VCSA 네트워크 목록", "VCSA NIC 말고 호스트 NIC 상태", "네트워크 목록 보여줘", "VM 네트워크 어댑터 보여줘",
                  "SDDC Manager NIC 상태", "VCSA 네트워크 어댑터 상태랑 디스크 상태", "VCSA VM 네트워크 어댑터 상태", "vCenter 의 호스트 NIC 상태",
                  "어제 VCSA NIC 상태", "VCSA 네트워크 어댑터 끊긴 적 있어?", "vcsa01 네트워크 어댑터 상태", "VCSA 네트워크 어댑터 상태 아닌 것"):
            with self.subTest(q):
                self.assertFalse(vcsa.asks_adapters(q))
        self.assertEqual(ask("VCSA 네트워크 어댑터 상태", name="bvx-testvm01")[1].read, 0)
        self.assertEqual(ask("VCSA 네트워크 어댑터 상태", name="VCSA")[1].read, 1)


if __name__ == "__main__":
    unittest.main()
