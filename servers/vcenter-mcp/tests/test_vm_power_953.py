"""VM power words and the guest list, what #1141 left (#953 C-14, C-15, C-16, C-18).

- C-14: a word that only contains a negation ("해외", "예외", "non-prod") or a negation of another thing ("백업 제외 태그",
  "without tools") turned the power on/off filter off -- _POWER_NEGATED was looked for anywhere in the sentence.
- C-15: "10.9.9.9 VM 전원 꺼줘" with no VM at that address said "찾지 못했습니다" and nothing of the order.
- C-18: "전원 on 인 VM 전부 꺼줘", "… 을 off 해줘" listed the VMs and nothing said none was switched.
- C-16: the plain guest list ("VM 게스트 IP 목록") went over the cap, as the full server sends it; #1141 refitted only the
  address answers.
- #1153 QA: a real negation away from the phrase was missed (P2-2), the read-only line was put under lists and how-tos and
  "VM 전원 꺼줘" listed the VMs already off (P3-1), and the refit cost the lean server's answers rows for nothing (P3-2).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_power_953
"""
import asyncio
import copy
import dataclasses
import unittest

import demo_dryrun
from vcenter_mcp import tools as T
from vcenter_mcp.tools import row_count, slim_result, wire_len

ONLY = "이 서버는 읽기 전용이라 VM 전원을 켜거나 끄지 않습니다."


def ask(text, name="", cap=2800):
    return asyncio.run(demo_dryrun.build(cap).query(request=text, name=name, limit=20))


class TestAnyNegationButWhatCannotBeOne(unittest.TestCase):
    """C-14 and #1153 QA P2-2: any negation in the sentence takes the filter off (the whole list is the lesser miss), but
    for the forms that cannot be one (checklist rows 1 and 12)."""

    ROWS = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "b", "power_state": "POWERED_OFF"},
            {"name": "c", "power_state": "POWERED_ON"}]
    # A word that holds a negation's letters, or a negation of something else: the state is read.
    ON = ("해외 리전 전원 on 인 VM", "예외 정책 걸린 전원 on 인 VM", "non-prod 전원 on 인 VM",
          "전원 on 인 VM 중 백업 제외 태그 붙은 것", "power on VMs without tools", "해외 power on VMs",
          "전원 on 인 VM 중 외부망 연결된 것", "nonprod 전원 on 인 VM", "notable 전원 on 인 VM", "야외 전원 on 인 VM",
          "해외에 있는 전원 on 인 VM", "전원 on 인 VM 중에 백업 제외 정책 걸린 것", "백업 제외 태그 붙은 전원 on 인 VM",
          "power on VMs without snapshots", "non-production power on VMs", "외부 접속 전원 on 인 VM")
    OFF = ("해외 리전 전원 off 인 VM", "전원 off 인 VM 중 예외 정책 걸린 것", "power off VMs without tools", "non-prod 전원 off 인 VM")
    # The power phrase itself negated -- before or after it, as #1141 QA R3 pinned (test_vm_address_953) and more.
    MAIN = ("non power on VMs", "without power on VMs", "except power on VMs", "aren't power on VMs",
            "전원 on 인 VM 들은 빼고", "전원 on 인 VM 이 아닌 것", "전원 on 인 것 말고", "전원 off 인 VM 도 제외하고",
            "power on VMs excluding web",
            # #1153 QA P2-2: away from the phrase, past "만", "전부", "목록", "the", "for", "currently".
            "전원 on 인 VM 만 빼고 보여줘", "전원 on 인 VM 만 제외", "전원 on 인 VM 전부 빼고", "전원 on 인 VM 모두 제외하고 보여줘",
            "전원 on 인 VM 목록은 빼고 보여줘", "전원 on 인 VM 목록 말고", "전원 on 된 VM 들만 빼고", "전원 off 인 VM 전부 제외",
            "except the power on VMs", "all VMs except for power on VMs", "excluding all power on VMs",
            "VMs that are not currently power on VMs", "don't show power on VMs", "don’t show power on VMs", "non-power on VMs",
            # ... and what main missed as well
            "VMs other than power on VMs", "exclude power on VMs", "전원 on 인 VM 외에", "전원 on 인 VM 외에 다른 VM",
            "전원 on 인 VM 을 뺀 목록", "전원 on 인 VM 뺀 나머지", "전원 on 인 VM 빼면 뭐 남아", "except the power off VMs",
            "exclude power off VMs", "not power off VMs",
            # In doubt it is a negation: beside a word that is none, a label that may be the order to leave out, 예외로.
            "해외 전원 on 인 VM 말고", "non-prod 말고 전원 on 인 VM", "전원 on 인 VM 은 예외로 하고 보여줘", "전원 on 인 VM 예외",
            "전원 on 인 VM 제외 목록", "전원 on 인 VM 제외 태그 붙은 것", "전원 on 인 VM 전부 제외 태그로", "전원 on 인 VM 예외 정책", "전원 on 인 VM 중 백업 제외 태그 붙은 것 빼고",
            "전원 on 인 VM 그외", "전원 on 인 가상머신외", "without any power on VMs", "power on VMs without those",
            "without tools, not power on VMs")

    def test_the_filter(self):
        for text in self.ON:
            with self.subTest(text):
                self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, text)], ["a", "c"])
        for text in self.OFF:
            with self.subTest(text):
                self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, text)], ["b"])
        for text in self.MAIN:
            with self.subTest(text):
                self.assertEqual(T.power_filter(self.ROWS, text), self.ROWS)

    def test_the_answer_is_the_plain_sentences(self):
        on = ask("전원 on 인 VM 목록")
        for text in ("해외 리전 전원 on 인 VM", "non-prod 전원 on 인 VM", "power on VMs without tools"):
            with self.subTest(text):
                self.assertEqual(ask(text)["matched"], on["matched"])
        self.assertNotIn("matched", ask("not power on VM 목록"))                    # main's: the whole list


class TestAPowerOrderIsSaidNotDone(unittest.TestCase):
    """C-15, C-18: the order is answered with what there is to read, and one line that no VM was switched."""

    LISTS = ("전원 on 인 VM 전부 꺼줘", "전원 on 인 VM 을 off 해줘", "power off the vm", "VM 게스트 IP 목록 보고 전부 꺼줘",
             "스냅샷 있는 VM 전부 꺼줘", "VM Tools 상태 보고 다 켜줘", "전원 off 인 VM 전부 켜 주세요", "VM 전원 꺼줘",
             "VM 강제로 꺼줘", "모든 VM 강제 종료해줘", "VM 재부팅 해줄 수 있어?", "VM 전부 꺼주실 수 있나요?", "VM 전부 꺼줘요.", "please restart the vm",
             "restart vm", "VM 전부 꺼줘, 급해")
    MISSED = (("10.9.9.9 VM 전원 꺼줘", "10.9.9.9"), ("IP 가 10.9.9.9 인 VM 전원 꺼줘", ""), ("10.9.9.9 VM 전원 켜줘", "10.9.9.9"))
    # No order: no line ("꺼주지 마" refuses the order itself, "끄면" asks what would happen).
    NONE = ("VM 목록 보여줘", "전원 on 인 VM 목록", "꺼진 VM 목록", "VM 전원 꺼주지 마", "VM 전원 끄면 영향 있어?",
            "VM 게스트 IP 목록", "스냅샷 있는 VM 목록",
            # #1153 QA P3-1: a list, a how-to, a history, a question about the order.
            "power on VM list", "power off VM 목록", "power off VM list", "show power on vm", "which power off vm has snapshots",
            "how to restart vm", "restart VM 이력", "reboot vm history", "shutdown vm list", "power off the vm list",
            "꺼줘도 되는 VM 목록", "VM 전원 켜줘야 하는 목록", "VM 전원 꺼줘도 되는 VM 있어?", "스냅샷 있는 VM 재부팅해줘도 괜찮아?",
            "VM Tools 업데이트하고 재부팅해줘야 하는 VM", "VM 전원 꺼달라고 했던 거 목록", "10.9.9.9 VM 전원 꺼줘도 돼?",
            "IP 가 10.9.9.9 인 VM 전원 꺼줘도 돼?")

    def test_the_line(self):
        for text in self.LISTS:
            with self.subTest(text):
                out = ask(text)
                self.assertTrue(out["headline"].startswith(ONLY + " "), out["headline"])
                self.assertTrue(row_count(out.get("data")))
        for text, name in self.MISSED:
            with self.subTest(text):
                out = ask(text, name=name)
                self.assertTrue(out["headline"].startswith(ONLY + " 게스트 대표 주소가 10.9.9.9 인 VM 을 찾지 못했습니다"),
                                out["headline"])
        for text in self.NONE:
            with self.subTest(text):
                self.assertNotIn("읽기 전용", str(ask(text).get("headline")))
        # The address that finds its VM keeps #1141's own line.
        found = ask("10.0.0.5 VM 전원 꺼줘", name="10.0.0.5")["headline"]
        self.assertTrue(found.startswith(T._READ_ONLY_VM_POWER), found)
        self.assertNotIn(ONLY + " ", found)

    def test_the_list_is_the_one_without_the_order(self):
        self.assertEqual(ask("전원 on 인 VM 전부 꺼줘")["matched"], ask("전원 on 인 VM 목록")["matched"])
        self.assertEqual(ask("전원 on 인 VM 전부 꺼줘")["data"], ask("전원 on 인 VM 목록")["data"])

    def test_the_orders_own_word_is_no_filter(self):
        # P3-1: "전원꺼" of the order (or of the order not to) was "the ones that are off" -- 63 VMs that are off already.
        rows = TestAnyNegationButWhatCannotBeOne.ROWS
        for text in ("VM 전원 꺼줘", "VM 전원 꺼주지 마", "VM 전원 꺼 주세요", "VM 전원 켜줘", "VM 전원 좀 꺼줘", "VM 전원 켜지 마"):
            with self.subTest(text):
                self.assertEqual(T.power_filter(rows, text), rows)
        self.assertNotIn("matched", ask("VM 전원 꺼줘"))
        for text, want in (("전원 꺼진 VM", ["b"]), ("전원 꺼져 있는 VM", ["b"]), ("전원꺼진 VM 목록", ["b"]), ("전원 켜진 VM", ["a", "c"]),
                           ("꺼진 VM 전원 켜줘", ["b"]), ("켜진 VM 전원 꺼줘", ["a", "c"]), ("전원 on 인 VM 전원 꺼줘", ["a", "c"])):
            with self.subTest(text):
                self.assertEqual([r["name"] for r in T.power_filter(rows, text)], want)

    def test_it_fits(self):
        # Measured as the lean server sends it (159). Under 1000 the REST list's one-row floor is main's (C-17).
        for cap in range(1000, 2801, 100):
            for text in self.LISTS[:4]:
                with self.subTest(cap=cap, text=text):
                    out = ask(text, cap=cap)
                    self.assertLessEqual(wire_len(slim_result(copy.deepcopy(out))), cap)
                    self.assertTrue(out["headline"].startswith(ONLY))


class TestAnOrderToSwitchOneObject(unittest.TestCase):
    """The order that names its VM -- the commonest form -- was answered {"state": "POWERED_ON"} alone, or no_match."""

    STATE = "bvx-testvm01 의 지금 전원 상태: 켜짐(POWERED_ON)."
    VM = (("bvx-testvm01 VM 전원 꺼줘", "bvx-testvm01"), ("VM 꺼줘", "bvx-testvm01"), ("그 VM 꺼줘", "bvx-testvm01"),
          ("bvx-testvm01 재부팅해줘", "bvx-testvm01"), ("bvx-testvm01 VM 재부팅해줘", "bvx-testvm01"), ("bvx-testvm01 좀 꺼줘", ""),
          ("bvx-testvm01 종료해 주세요", ""), ("bvx-testvm01 켜줘", ""), ("power off bvx-testvm01", "bvx-testvm01"),
          ("please restart the vm bvx-testvm01 now", "bvx-testvm01"), ("꺼줘", "bvx-testvm01"),
          # QA of #1172, P3: in English with no name in the call, and how the order is to be carried out before the verb.
          ("power off bvx-testvm01 vm", ""), ("power off bvx-testvm01 vm", "bvx-testvm01"), ("power off bvx-testvm01", ""),
          ("please restart the vm bvx-testvm01 now", ""), ("can you shut down bvx-testvm01?", ""),
          ("bvx-testvm01 강제 종료해줘", ""), ("bvx-testvm01 강제 종료해줘", "bvx-testvm01"), ("bvx-testvm01 VM 강제로 꺼줘", "bvx-testvm01"),
          ("bvx-testvm01 지금 바로 재부팅해줘", "bvx-testvm01"), ("bvx-testvm01 VM 을 당장 꺼줘", "bvx-testvm01"), ("bvx-testvm01 다시 켜줘", ""))
    # No order, or an order for something else of the object: the answer it had.
    NONE = (("bvx-testvm01 VM 전원 상태", "bvx-testvm01"), ("bvx-testvm01 VM 전원 꺼줘도 돼?", "bvx-testvm01"),
            ("bvx-testvm01 VM 정보", "bvx-testvm01"), ("bvx-testvm01 VM 전원 꺼주지 마", "bvx-testvm01"),
            ("how to power off bvx-testvm01", "bvx-testvm01"), ("bvx-testvm01 알림 꺼줘", "bvx-testvm01"),
            ("how to power off bvx-testvm01", ""), ("power off bvx-testvm01 history", ""))
    # QA of #1172, P3 and F3: something else of the object, or an order whose object is not made out. Nothing was changed, and the
    # line says that -- not that no VM was switched.
    ANOTHER = (("esx08 SSH 서비스 재시작해줘", "esx08"), ("esx08 SSH 서비스 강제로 재시작해줘", "esx08"), ("bvx-testvm01 내일 재부팅해줘", "bvx-testvm01"),
            ("bvx-testvm01 VM 순서대로 꺼줘", "bvx-testvm01"), ("nope-x1 순서대로 꺼줘", "nope-x1"),
            ("bvx-testvm01 네트워크 어댑터 꺼줘", "bvx-testvm01"), ("bvx-testvm01 VM 네트워크 어댑터 1 꺼줘", "bvx-testvm01"),
            ("bvx-testvm01 Tools 재시작해줘", "bvx-testvm01"), ("bvx-testvm01 게스트 서비스 재시작해줘", "bvx-testvm01"),
            ("bvx-testvm01 vmnic0 꺼줘", "bvx-testvm01"))

    def test_what_a_power_order_switches(self):
        for text, name in (("전원 on 인 VM 을 off 해줘", ""), ("VM 5대 꺼줘", ""), ("esx08 에 있는 VM들 모두 지금 바로 종료해줘", ""), ("꺼진 VM 빼고 다 꺼줘", ""),
                           ("그거 꺼줘", ""), ("스냅샷 찍고 꺼줘", ""), ("web-01 꺼줘", ""), ("'web-01' 을 꺼줘", ""), ("payroll 꺼줘", "payroll"),
                           ("esx08 호스트 재부팅해줘", ""), ("DRS 는 두고 VM 꺼줘", ""), ("VM 전원을 꺼줘", ""), ("켜줘", "")):
            with self.subTest(text, order="a machine"):
                self.assertTrue(T.orders_vm_power(text, name))
        for text in ("rainbow-cluster DRS 꺼줘", "rainbow-cluster HA 꺼줘", "HA 좀 꺼줘", "VM 네트워크 어댑터 꺼줘", "VM Tools 재시작해줘", "게스트 서비스 재시작해줘",
                     "esx08 SSH 서비스 재시작해줘", "알림 전부 꺼줘", "esx08 vmnic0 꺼줘", "VM 목록 보고 DRS 꺼줘", "payroll 꺼줘"):
            with self.subTest(text, order="another thing"):
                self.assertFalse(T.orders_vm_power(text))
                self.assertEqual(T.order_refused(text), T._READ_ONLY_ANY)
                self.assertNotIn("전원을 켜거나", str(ask(text)))
        self.assertTrue(T.orders_vm_power("x" * 20000 + " VM 꺼줘"))

    def test_no_order_goes_without_a_line(self):
        # QA of #1172, F3: a word between the VM and the verb took the line away, and the list alone reads as done.
        for text in ("DRS 강제로 꺼줘", "VM 안전하게 종료해줘", "꺼진 VM 전부 자동으로 켜줘", "VM 순서대로 재부팅해줘", "VM 하나씩 재시작해줘",
                     "VM 한꺼번에 꺼줘", "VM 오늘 밤에 꺼줘", "VM 내일 재부팅해줘", "VM 3시에 꺼줘", "모든 VM 게스트 OS 재부팅해줘", "bvx-testvm01 VM 순서대로 꺼줘",
                     "VM Tools 재시작해줘", "rainbow-cluster DRS 꺼줘", "HA 꺼줘"):
            with self.subTest(text):
                self.assertTrue(ask(text)["headline"].startswith(T._READ_ONLY_ANY))
        for text in ("VM 전원 꺼줘", "VM 10대만 꺼줘", "esx08 에 있는 VM 다 꺼줘"):
            with self.subTest(text, power="a VM's"):
                self.assertTrue(ask(text)["headline"].startswith(ONLY))
        for text in ("호스트 재부팅해줘", "ESXi 호스트 강제로 재부팅해줘"):
            self.assertTrue(ask(text)["headline"].startswith(T._READ_ONLY_POWER))
        self.assertEqual([T.order_refused(q) for q in ("VM 목록 보여줘", "VM 전원 꺼주지 마", "VM 꺼줘도 돼?", "how to restart vm", "")], [""] * 5)
        for cap in range(1000, 2801, 200):
            for text in ("VM 강제로 꺼줘", "VM Tools 재시작해줘", "rainbow-cluster DRS 꺼줘"):
                with self.subTest(text, cap=cap):
                    self.assertLessEqual(wire_len(slim_result(copy.deepcopy(ask(text, cap=cap)))), cap)

    def test_the_line_and_the_state(self):
        for text, name in self.VM:
            with self.subTest(text):
                out = ask(text, name=name)
                self.assertEqual(out["headline"], f"{ONLY} {self.STATE}")
                self.assertTrue(out["ok"])
                self.assertEqual(out["resolved_name"], "bvx-testvm01")
                self.assertNotIn("refused_order", out)
        for text, name in self.NONE:
            with self.subTest(text):
                self.assertNotIn("읽기 전용", str(ask(text, name=name)))
        for text, name in self.ANOTHER:
            with self.subTest(text, order="another thing"):
                out = ask(text, name=name)
                self.assertTrue(str(out.get("headline")).startswith(T._READ_ONLY_ANY), out.get("headline"))
                self.assertNotIn("전원을 켜거나", str(out))
                self.assertNotIn("전원 상태:", str(out.get("headline")))

    def test_an_object_that_is_no_vm_or_is_not_there(self):
        host = ask("esx08 재부팅해줘", name="esx08")
        self.assertEqual(host["headline"], f"{T._READ_ONLY_POWER} esx08 의 지금 전원 상태: 켜짐(POWERED_ON).")
        for text in ("restart esx08", "restart esx08 host", "esx08 강제로 재부팅해줘"):
            with self.subTest(text):
                self.assertEqual(ask(text)["headline"], host["headline"])
        for text in ("power off nope-x1 vm", "nope-x1 강제로 꺼줘", "can you power off the vm nope-x1?"):
            with self.subTest(text):
                self.assertTrue(ask(text)["headline"].startswith(f"{T._READ_ONLY_POWER} 'nope-x1' 이라는 이름의 객체가 없습니다"))
        gone = ask("nope-xx VM 전원 꺼줘", name="nope-xx")
        self.assertEqual(gone["error"], "not_found")
        self.assertTrue(gone["suggested_reply"].startswith(f"{T._READ_ONLY_POWER} 'nope-xx' 이라는 이름의 객체가 없습니다"))
        self.assertEqual(gone["headline"], gone["suggested_reply"])
        gone = ask("nope-x1 재부팅해줘", name="nope-x1")                      # no read matched the order: the name is looked up
        self.assertTrue(gone["suggested_reply"].startswith(f"{T._READ_ONLY_POWER} 'nope-x1' 이라는 이름의 객체가 없습니다"))

    def test_a_state_that_cannot_be_read_is_said_so(self):
        for got in ({"error": "http_error", "status": 503}, None):
            svc = demo_dryrun.build(2800)

            async def body(request, name="", _got=got, **_kw):
                return dict(_got) if _got else _got
            svc._query_body = body
            out = asyncio.run(svc._power_order_answered({"error": "no_match"}, "web-01 재부팅해줘", ""))
            self.assertEqual(out["headline"], f"{T._READ_ONLY_POWER} 'web-01' 의 상태는 읽지 못했습니다.")

    def test_another_answer_about_the_vm_keeps_its_own_line(self):
        out = ask("bvx-testvm01 스냅샷 찍고 꺼줘", name="bvx-testvm01")
        self.assertIn("읽기 전용", out["headline"])
        self.assertIn("bvx-testvm01에는 스냅샷이 없습니다", out["headline"])

    def test_it_fits(self):
        for cap in range(1000, 2801, 100):
            for text, name in self.VM[:4]:
                with self.subTest(cap=cap, text=text):
                    out = ask(text, name=name, cap=cap)
                    self.assertLessEqual(wire_len(slim_result(copy.deepcopy(out))), cap)

    def test_what_an_order_names(self):
        for text, name, want in (("bvx-testvm01 재부팅해줘", "", "bvx-testvm01"), ("web-01 VM 좀 꺼줘", "", "web-01"),
                                 ("이 VM 꺼줘", "web", "web"), ("알림 꺼줘", "", ""), ("esx08 SSH 서비스 재시작해줘", "", ""),
                                 ("esx08 SSH 서비스 재시작해줘", "esx08", ""), ("web-01 VM 전원 상태", "web-01", ""),
                                 ("shut down web-01", "web-01", "web-01"), ("shut down web-01", "", "web-01"),
                                 ("power off web-01 vm", "", "web-01"), ("Reboot the VM WEB-01 please.", "", "WEB-01"), ("web-01 VM 을 강제로 꺼줘", "", "web-01"),
                                 ("web-01 지금 바로 재부팅해줘", "", "web-01"), ("web-01 VM 스냅샷 강제로 꺼줘", "web-01", ""),
                                 # In English a name has a digit in it: these are lists, how-tos and other things.
                                 ("power off vm", "", ""), ("power off vm list", "", ""), ("power off 5 vm", "", ""), ("power on-demand vm1", "", ""),
                                 ("restart vcenter services", "", ""), ("restart vmnic0", "", ""), ("restart kb-440685", "", ""),
                                 ("how to reboot web-01", "", ""), ("power off web-01 and web-02", "", ""), ("power off web-01", "web-02", "")):
            with self.subTest(text, name=name):
                self.assertEqual(T.ordered_name(text, name), want)


class TestAStateNamedToBeLeftOut(unittest.TestCase):
    """"전원 꺼진 VM 빼고 보여줘" listed the VMs that are off."""

    ROWS = TestAnyNegationButWhatCannotBeOne.ROWS + [{"name": "s", "power_state": "SUSPENDED"}]
    NOT_OFF = ("전원 꺼진 VM 빼고 보여줘", "꺼진 VM 말고", "꺼진 거 빼고 VM 보여줘", "꺼져 있는 VM 은 제외하고 목록", "꺼진 VM 이 아닌 것",
               "꺼진 VM 은 필요 없고 VM 목록 보여줘", "꺼진 VM들은 빼줘", "꺼진 VM 외에는 다 보여줘",
               "VMs except powered off ones", "list VMs without powered-off VMs", "꺼진 서버 뺀 목록", "꺼진 VM 빼고 목록", "꺼져 있는 VM 제외",
               "except powered off vms", "꺼진 VM 제외해줘", "꺼진 VM 제외시키고 보여줘", "꺼진 VM 제외한 목록", "꺼진 VM 빼 주세요")
    ON = ("꺼진 VM 말고 켜진 VM 보여줘", "꺼진 VM 필요 없고 켜진 것만", "켜진 VM 보여줘, 꺼진 건 빼고")     # the state it wants is named: not the suspended
    NOT_ON = ("켜진 VM 만 빼고", "켜져 있는 VM 말고", "실행 중인 VM 제외하고", "VMs not powered on")
    # The state is the filter: what is left out is something else, or nothing is.
    OFF = ("꺼진 VM 목록", "꺼진 VM 중 템플릿 제외", "vCLS 빼고 꺼진 VM", "꺼진 VM 제외 태그", "꺼진 VM 은 스냅샷 빼고 보여줘", "꺼진 VM 말고도 다른 VM",
           "꺼진 VM 외부 IP", "꺼진 VM 이 아닌지 확인", "powered off VMs not in cluster A",
           # QA of #1172, F2: about the ones that are off -- what may go, what was done with them.
           "꺼진 VM 필요 없는 거 찾아줘", "꺼진 VM 필요없으면 지워도 돼?", "꺼진 VM 빼도 돼?", "꺼진 VM 빼내서 다른 호스트로", "꺼진 VM 제외됐어?", "꺼진 VM 뺄까?",
           "꺼진 VM 말고도 보여줘", "꺼진 VM 제외 목록 있어?", "꺼진 VM 필요 없어?", "켜진 VM 말고 꺼진 VM")
    # F1: asked NOT to leave them out -- every VM.
    ALL = ("꺼진 VM 빼지 말고 보여줘", "꺼진 VM 제외하지 말고 전체 VM 보여줘", "꺼진 VM 제외 없이 전부", "꺼진 VM 빼먹지 말고", "꺼진 VM 도 빼지 말고 다 보여줘",
           "꺼진 VM 누락하지 말고 전체 목록", "켜진 VM 은 빼지 마", "꺼진 VM 빼고 싶지 않아", "do not exclude powered off vms", "don't exclude the powered off VMs",
           "show all vms without excluding powered off", "never leave out powered-off VMs")

    def test_the_rows(self):
        for texts, want in ((self.NOT_OFF, ["a", "c", "s"]), (self.ON, ["a", "c"]), (self.NOT_ON, ["b", "s"]), (self.OFF, ["b"]), (self.ALL, ["a", "b", "c", "s"])):
            for text in texts:
                with self.subTest(text):
                    self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, text)], want)

    def test_the_answers(self):
        on, off = ask("켜진 VM 목록")["matched"], ask("꺼진 VM 목록")["matched"]
        for text in ("꺼진 VM 빼지 말고 보여줘", "꺼진 VM 제외하지 말고 전체 VM 보여줘", "do not exclude powered off vms", "꺼진 VM 빼지 말고 Tools 상태",
                     "꺼진 VM 빼지 말고 정리 대상 검토", "꺼진 VM 빼지 말고 VM 게스트 IP 목록"):
            with self.subTest(text, of="all"):
                out = ask(text)
                self.assertNotIn("matched", out)
                self.assertIn("전체 188대", out["headline"])
        for text, want in (("전원 꺼진 VM 빼고 보여줘", on), ("켜진 VM 만 빼고 목록 보여줘", off), ("꺼진 VM 빼고 VM 게스트 IP 목록", on),
                           ("꺼진 VM 빼고 Tools 상태", on), ("켜진 VM 빼고 정리 대상 검토", off), ("꺼진 VM 빼고 정리 대상 검토", on), ("꺼진 VM 빼고 다 꺼줘", on)):
            with self.subTest(text):
                self.assertEqual(ask(text)["matched"], want)

    def test_rows_without_a_state_and_the_column_of_two(self):
        bare = [{"name": "a"}]
        self.assertEqual(T.power_filter(bare, "꺼진 VM 빼고"), bare)
        two = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "s", "power_state": "SUSPENDED"}]
        self.assertEqual(T.without_constant_power(two, "꺼진 VM 빼고", 1000), two)
        self.assertEqual(T.without_constant_power(two[:1], "꺼진 VM 빼고", 1000), [{"name": "a"}])


class TestThePlainGuestListFits(unittest.TestCase):
    """C-16, measured as each server sends the answer: the full one unslimmed, which went over; the lean one slimmed, with
    the starter chips and the chip lines in the note, which never did and must not pay rows for the other."""

    SENTENCES = ("VM 게스트 IP 목록", "VM 게스트 정보", "꺼진 VM 게스트 IP", "켜진 VM IP 목록", "VM IP 목록", "VM 게스트 OS 목록")

    @staticmethod
    def sent(text, cap, lean, limit=15):
        svc = demo_dryrun.build(cap)
        svc.config = dataclasses.replace(svc.config, lean_tools=lean)
        out = asyncio.run(svc.query(request=text, limit=limit))
        rows = row_count(out.get("data"))
        if lean:                                                  # server.py, _make_lean
            out = slim_result(out)
            T.suggest.starter(out, text, cap, wire_len, True)
            out = T.next_into_note(out, cap, True)
        return rows, wire_len({k: v for k, v in out.items() if not str(k).startswith("_")})

    def test_what_is_sent_is_within_the_cap(self):
        for lean in (True, False):
            for cap in range(1000, 2801, 50):
                for text in self.SENTENCES:
                    with self.subTest(lean=lean, cap=cap, text=text):
                        rows, size = self.sent(text, cap, lean)
                        self.assertLessEqual(size, cap)
                        self.assertGreater(rows, 0)

    def test_the_lean_answer_keeps_its_rows(self):
        # #1153 QA P3-2: 7 rows became 3.
        for text, cap, rows in (("켜진 VM IP 목록", 1000, 7), ("켜진 VM IP 목록", 1200, 12), ("VM 게스트 IP 목록", 1200, 7)):
            with self.subTest(text, cap=cap):
                self.assertEqual(self.sent(text, cap, True, limit=20)[0], rows)


if __name__ == "__main__":
    unittest.main()
