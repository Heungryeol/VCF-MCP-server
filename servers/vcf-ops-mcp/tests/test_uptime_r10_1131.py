"""#1131 QA 10회차: "말고" 는 main 그대로(N-4 철회, R10-1) -- 순위 경로의 거절. 그 밖의 10회차 문장(R10-2 종류 고르기, P3-a 주제어,
Codex P2 L1403 일부만 풀린 범위 목록, "상위 0", 읽지 못한 낱말)은 관리자 결정 4(12-20)로 범위·대상 좁히기를 끈 뒤 main 의 답이다.

QA r10 for #1131: "말고" matches inside "말고도" as on main (r9 N-4 withdrawn -- the ranking route had lost main's
refusal, R10-1). The other r10 sentences (R10-2, P3-a, the Codex P2 on a partly resolved scope list, the zero count)
are main's answers since admin decision 4 turned the scope and target narrowing off.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uptime_r10_1131
"""
import unittest

import test_scope_trend as T
from product_mcp import scope
from test_uptime_allow_r8_1131 import ask, first_line, rows, uptime_keys
from test_uptime_scope_1127 import UptimeLab, ask as ask_uptime, names

ALL = ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"]
# main's whole VM table in the corpus lab (corpus line 1087 on 951a792).
ALL_VMS = ["app-uptime", "brcm-mcp-photon5-build", "bvx-mcp", "esx10", "ks-ops", "ks-vsp-d229f", "no-data", "old-off",
           "prod-db", "web-01"]


def refused_as_main(test, out, name):
    """main's refusal of a ranking without a name: no table, and the name the sentence said is what it cannot leave out."""
    test.assertNotIn("reply", out, out)
    said = out["suggested_reply"]
    test.assertIn(f"'{name}' 를 뺀", said)
    test.assertIn("아직 계산하지 못합니다", said)


class TestAsWellAsKeepsMainsRefusal(unittest.TestCase):
    """R10-1: with r9's `말고(?!도)` the ranking route read "<name> 말고도 …" as that name's scope -- the VMs of the very
    host the sentence went past. main refused; so does this branch again (corpus 304, 1056-1088)."""

    def test_the_ranking_sentences_are_refused(self):
        for q, name in (("esx08 말고도 메모리 사용률 높은 VM 있나요", "esx08"), ("ks-mgmt-cl01 말고도 VM CPU 사용률 상위 3", "ks-mgmt-cl01"),
                        ("esx08 말고도 VM CPU 사용률 높은 순", "esx08"), ("esx08 말고도요 VM CPU 사용률 높은 순", "esx08"),
                        ("esx08 호스트 말고도 VM CPU 사용률 높은 순", "esx08"), ("web-01 말고도 메모리 많이 쓰는 VM", "web-01"),
                        ("esx08 말고도 메모리 많이 쓰는 VM 상위 3", "esx08"),
                        ("esx08 말고도 esx09 CPU 사용률 높은 VM", "esx08"), ("esx08 말고도 esx09 VM CPU 사용률 높은 순", "esx08"),
                        ("esx08 말고도 CPU 사용률 높은 호스트", "esx08"), ("ks-mgmt-cl01 말고도 호스트 CPU 사용률 상위", "ks-mgmt-cl01"),
                        ("esx08 말고도 호스트 CPU 추이", "esx08"),
                        ("ks-mgmt-cl01 말고도 다른 클러스터 VM 메모리 사용률 높은 순", "ks-mgmt-cl01")):
            with self.subTest(q=q):
                refused_as_main(self, ask(q, "MEM"), name)

    def test_the_plain_lab_line_304_too(self):
        refused_as_main(self, ask("esx08 말고도 esx09 CPU 사용률 높은 VM"), "esx08")

    def test_a_marker_after_a_subject_particle_is_refused(self):
        # "esx08 이 말고도": _EXCLUDE takes no 이/가, so the unread-exclusion marker (_UNREAD_KO) is what stops it --
        # with r9's `말고(?!도)` there too the sentence went on to rank or narrow with esx08 in it.
        for q, lab in (("esx08 이 말고도 VM CPU 사용률 높은 순", "MEM"), ("esx08가 말고도 메모리 사용률 높은 VM", "MEM")):
            with self.subTest(q=q):
                self.assertEqual(scope.unread_exclusion(q), ("marker", "말고"))
                out = ask(q, lab)
                self.assertNotIn("reply", out, out)
                self.assertIn("빼라는 말('말고')은 있는데 뺄 이름을 읽지 못했습니다", out["suggested_reply"])
        # The uptime table reads no exclusion since the r12 decision: main's whole table, nothing said (r10-r11
        # refused it, be4e8ae said the marker was not read).
        out = ask("esx08 이 말고도 호스트 업타임")
        self.assertEqual(rows(out), ALL)
        self.assertEqual(uptime_keys(out), [])
        self.assertEqual(first_line(out), "호스트 3개의 System Uptime입니다.")

    def test_the_marker_is_mains(self):
        self.assertEqual(scope.excluded("esx08 말고도 메모리 사용률 높은 VM 있나요"), ["esx08"])
        self.assertEqual(scope.unread_exclusion("esx08 말고도 VM CPU 사용률 높은 순")[0], "")


class TestTheR10SentencesAreMainsTable(unittest.TestCase):
    """R10-2 ("<scope> 모든 호스트 빼고": the asked kind taken out), P3-a (a topic remark), the zero count and a done
    word: each is main's whole table again, nothing narrowed and nothing said. Checked against main's code."""

    HOSTS = ("ks-mgmt-cl01 모든 호스트 빼고 업타임", "ks-mgmt-cl01 전체 호스트 빼고 업타임", "ks-mgmt-cl01 소속 호스트 빼고 업타임",
             "ks-mgmt-cl01 에 속한 호스트 빼고 업타임", "ks-mgmt-cl01 의 모든 호스트 제외하고 업타임", "ks-mgmt-cl01 모든 호스트 말고 업타임",
             "ks-mgmt-cl01 전체 호스트 제외 호스트 업타임", "ks-mgmt-cl01 의 호스트 빼고 업타임", "ks-mgmt-cl01 의 모든 호스트 업타임",
             "ks-mgmt-cl01 전체 호스트 업타임 알려줘", "ks-mgmt-cl01 소속 호스트 업타임", "ks-mgmt-cl01 전체 호스트 업타임",
             "VM 말고 esx08 호스트 업타임", "ks-mgmt-cl01 모든 호스트 빼고 VM 업타임",
             "esx08 은 확인, 호스트 업타임", "esx08 은 확인, 호스트 업타임 알려줘", "esx08 은 좀, 호스트 업타임 알려줘",
             "esx08 은 좀. 호스트 업타임 알려줘", "esx08 은 보여, 호스트 업타임 알려줘", "esx08 은 지금, 호스트 업타임",
             "esx08 은 값, 호스트 업타임", "esx08 호스트는 좀, 업타임", "esx08은 확인, 호스트 업타임", "ks-mgmt-cl01 은 좀, 호스트 업타임",
             "esx08 호스트는 업타임 얼마야?", "esx08 호스트는 업타임 얼마나 됐어, 알려줘", "esx08 은, 호스트 업타임",
             "esx08 호스트 업타임은 얼마야.", "esx08 호스트 업타임 알려줘.", "esx08 의 호스트 업타임 알려줘, 지금.",
             "esx08 은 확인했어 호스트 업타임", "esx08 호스트 확인했어 업타임")
    VMS = ("esx08 모든 VM 빼고 업타임", "esx08 전체 VM 제외 업타임", "esx08 에 속한 VM 빼고 가상머신 업타임",
           "ks-mgmt-cl01 모든 VM 빼고 VM 업타임")
    ZERO = ("esx08 상위 0 호스트 업타임", "esx08 top 0 호스트 업타임", "esx08 상위 00 호스트 업타임")

    def test_the_whole_table(self):
        for q in self.HOSTS + self.VMS:
            with self.subTest(q=q):
                out = ask(q)
                want = ALL if q in self.HOSTS else ALL_VMS
                self.assertEqual(rows(out), want)
                self.assertEqual(first_line(out), f"{'호스트' if want == ALL else '가상 머신'} {len(want)}개의 System Uptime입니다.")
                self.assertEqual(uptime_keys(out), [])
        for q in self.ZERO:
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(rows(out), ALL)
                self.assertIn("긴·짧은 순서를 읽지 못해 자르지 않음", first_line(out))
                self.assertEqual(uptime_keys(out), [])

    def test_a_read_exclusion_phrase_is_mains_table(self):
        # The cluster with the kind word right after it is a read exclusion (scope._EXCLUDE); be4e8ae took cl01's hosts
        # out, and since the r12 decision the table is main's whole one.
        out = ask("ks-mgmt-cl01 호스트 빼고 업타임")
        self.assertEqual(rows(out), ALL)
        self.assertEqual(uptime_keys(out), [])


def _lab_with_a_second_esx09():
    """esx09.other.lab beside esx09.rainbow.lab: the short name esx09 matches two hosts (Codex's UptimeLab extension)."""
    lab = UptimeLab()
    host = T.res("h9", "esx09.other.lab", "HostSystem")
    lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [host]
    lab.children["c2"] = lab.children["c2"] + [host]
    vm = T.res("v9", "other-vm", "VirtualMachine")
    lab.kinds["VirtualMachine"] = lab.kinds["VirtualMachine"] + [vm]
    lab.vms["h9"] = [vm]
    lab.children["h9"] = [vm]
    lab.SECONDS = dict(UptimeLab.SECONDS, h9=3 * 86400.0, v9=4 * 86400.0)
    return lab


class TestAPartlyResolvedScopeListIsMainsTable(unittest.TestCase):
    """Codex P2 (tools.py L1403): "ks-mgmt-cl01 및 esx09 의 VM 업타임" with esx09 in two domains gave the cluster's VMs
    alone (e21b33c refused it instead). No list is read as a scope since decision 4: main's whole table, the second
    domain's host and VM included -- nothing named is dropped."""

    def test_the_whole_table(self):
        vms = ["bvx-mcp", "ks-ops", "ks-vsp-d229f", "no-data", "old-off", "other-vm", "prod-db"]
        hosts = ["esx08.rainbow.lab", "esx09.other.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"]
        for q, want in (("ks-mgmt-cl01 및 esx09 의 VM 업타임", vms), ("esx09 및 ks-mgmt-cl01 의 VM 업타임", vms),
                        ("esx09 의 VM 업타임", vms), ("ks-mgmt-cl01 및 esx09.other.lab 의 VM 업타임", vms),
                        ("ks-mgmt-cl01 및 esx10 의 VM 업타임", vms),
                        ("esx08 및 esx09 호스트 업타임", hosts), ("ks-mgmt-cl01, esx09 의 호스트 업타임", hosts)):
            with self.subTest(q=q):
                out = ask_uptime(q, _lab_with_a_second_esx09())
                self.assertEqual(names(out), want)
                self.assertFalse([k for k in out["used"] if k.startswith("uptime")], out["used"])
                self.assertNotIn("범위", first_line(out))


if __name__ == "__main__":
    unittest.main()
