"""IP 로 등록된 객체는 주소 전체가 이름이다: 10.10.10.8 을 물으면 10.10.20.8 이 함께 나오고, 없는 10.10.10.99 에 다른 호스트의 표가 나왔다.
An object registered by its address is named by all of it: 10.10.10.8 brought 10.10.20.8 along, and 10.10.10.99, which is not
registered, was answered with other hosts' values (2026-12-24).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_address_name_1224
"""
import asyncio
import unittest
from unittest import mock

import test_uptime_allow_r8_1131 as U
from product_mcp import scope, slowdown
from product_mcp.objname import first_label

ADDRESSES = ("10.10.10.8", "10.10.10.9", "10.10.20.8")


class AddressLab(U.CorpusLab):
    def __init__(self):
        super().__init__("U")
        self.kinds, self.children, self.SECONDS = dict(self.kinds), dict(self.children), dict(self.SECONDS)
        for i, name in enumerate(ADDRESSES):
            host = U.T.res(f"ip{i}", name, "HostSystem")
            self.kinds["HostSystem"] = self.kinds["HostSystem"] + [host]
            self.children["c1"] = self.children["c1"] + [host]
            self.children[f"ip{i}"] = []
            self.SECONDS[f"ip{i}"] = (11 + i) * 86400.0


def ask(request, name):
    if not U._INDEX:
        U.ask("호스트 업타임")
    U.paging.clear()
    svc = U.ToolService(U.Config(api_host="ops", api_user="u", api_password="p", max_response_chars=2800), U._INDEX[0], AddressLab())
    return asyncio.run(svc.query(request=request, name=name)) or {}


class TestAnAddressIsComparedWhole(unittest.TestCase):

    def test_the_one_host_is_answered(self):
        for name in ADDRESSES:
            with self.subTest(name):
                self.assertEqual(U.rows(ask("이 호스트 업타임은?", name)), [name])

    def test_an_address_not_registered_is_not_found(self):
        for name in ("10.10.10.99", "10.10.10.80", "10.99.1.1", "10.10", "10"):
            for request in ("호스트 업타임", "그 호스트 업타임"):
                with self.subTest(name, request=request):
                    out = ask(request, name)
                    self.assertEqual(out.get("error"), "not_found", out)
                    self.assertIn(name, out["detail"])

    def test_the_address_said_in_the_sentence(self):
        """With the name field empty every host's table was given, for an address not registered too."""
        for request in ("10.10.10.8 호스트 업타임", "호스트 10.10.10.8 업타임 알려줘", "10.10.10.8 업타임"):
            with self.subTest(request):
                self.assertEqual(U.rows(ask(request, "")), ["10.10.10.8"])
        everything = U.rows(ask("호스트 업타임", ""))
        for request in ("10.10.10.8 빼고 호스트 업타임", "10.10.10.8, 10.10.10.9 호스트 업타임", "10.10.10.8~10 호스트 업타임", "10.10.10.0/24 호스트 업타임"):
            with self.subTest(request):                                    # no one host: as it was
                self.assertEqual(U.rows(ask(request, "")), everything)

    def test_a_failed_lookup_is_not_no_such_host(self):
        """The list that cannot be read says so, and does not say that the address is not there."""
        class Down(AddressLab):
            async def send(self, prepared):
                if prepared.method == "GET" and (prepared.query or {}).get("name"):
                    return 503, {"message": "down"}, {}
                return await super().send(prepared)
        with mock.patch(__name__ + ".AddressLab", Down):
            out = ask("10.10.10.8 호스트 업타임", "")
        self.assertEqual(out.get("error"), "read_failed", out)
        self.assertIn("조회하지 못했습니다", out["suggested_reply"])

    def test_hangul_before_the_address(self):
        for request in ("서버10.10.10.8 호스트 업타임", "호스트10.10.10.8 업타임"):
            with self.subTest(request):
                self.assertEqual(U.rows(ask(request, "")), ["10.10.10.8"])

    def test_a_version_is_no_address(self):
        """"ESXi 9.1.1.0 호스트 업타임" found no host by that name (QA of 1224b, P2-4)."""
        everything = U.rows(ask("호스트 업타임", ""))
        for request in ("ESXi 9.1.1.0 호스트 업타임", "9.1.1.0 호스트 업타임", "ESXi 8.0.3.10 호스트 업타임"):
            with self.subTest(request):
                out = ask(request, "")
                self.assertEqual(U.rows(out), everything)
                self.assertIn("은(는) 버전으로 읽어 이 표를 거르지 않았습니다", U.first_line(out))
        self.assertNotIn("버전", U.first_line(ask("10.10.10.8 호스트 업타임", "")))

    def test_a_short_name_still_finds_its_fqdn(self):
        for name in ("esx08", "ESX08", "esx08.rainbow.lab"):
            with self.subTest(name):
                self.assertEqual(U.rows(ask("호스트 업타임", name)), ["esx08.rainbow.lab"])


class TestTheLabel(unittest.TestCase):

    def test_first_label(self):
        for name, label in (("esx08.rainbow.lab", "esx08"), (" ESX08 ", "esx08"), ("10.10.10.8", "10.10.10.8"), ("10.10.10.80", "10.10.10.80"),
                            ("10.10.10.8_eui.0025", "10.10.10.8_eui.0025"), ("10gbe-host.lab", "10gbe-host"), ("", ""), (None, "")):
            with self.subTest(name):
                self.assertEqual(first_label(name), label)

    def test_a_scope_and_an_alert_target(self):
        objs = dict(enumerate(ADDRESSES + ("esx08.rainbow.lab",)))
        self.assertEqual(scope._match(objs, "10"), {})
        self.assertEqual(scope._match(objs, "10.10.10.8"), {0: "10.10.10.8"})
        self.assertEqual(scope._match(objs, "esx08"), {3: "esx08.rainbow.lab"})
        for asked in ("10", "10.10.10", "10.10.10.80"):
            self.assertFalse(slowdown.name_fits(asked, "10.10.10.8"), asked)
        self.assertTrue(slowdown.name_fits("10.10.10.8", "10.10.10.8"))
        self.assertTrue(slowdown.name_fits("esx08", "esx08.rainbow.lab"))


if __name__ == "__main__":
    unittest.main()
