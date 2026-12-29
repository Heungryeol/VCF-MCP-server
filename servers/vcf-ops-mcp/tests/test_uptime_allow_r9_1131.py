"""#1131 QA 9회차의 문장들 -- 관리자 결정 4(12-20) 뒤로는 main 의 답, 그리고 남은 것: "말고도"(N-4 철회), 라벨 여럿(N-6).

9회차는 허용 목록의 낱말 감사(N-1 "됐어/돼"), 낱말 앞 "!"·"~"(N-2), 덜 지운 구절과 흔한 묻는 말(N-3), 범위 이름 자르기(Codex P2
L1405)였다. 결정 4 가 범위·대상 좁히기와 허용 목록을 통째로 껐으므로 그 문장은 모두 main 의 표다(이 파일이 고정한다). "esx08 은 됐어,
호스트 업타임" 류는 main 의 named() 경로 그대로다 -- 이 랩에서는 main 과 같은 전체 표.

QA r9 sentences for #1131, main's answers since admin decision 4 turned the narrowing and its allow list off; the
"말고도" withdrawal (N-4) and every label judged (N-6) stay.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uptime_allow_r9_1131
"""
import json
import unittest

import test_scope_trend as T
from product_mcp import scope
from test_uptime_allow_r8_1131 import ask, first_line, load, only_what_was_left_out, rows, uptime_keys
from test_uptime_scope_1127 import NARROWING_KEYS, UptimeLab, ask as ask_uptime

ALL = ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"]


class TestTheR9SentencesAreMainsTable(unittest.TestCase):
    """Every r9 sentence the allow list narrowed or kept whole with a line: main's whole host table, nothing narrowed
    and nothing said about a name. Checked against main's code when written.
    9회차 문장 -- 허용 목록이 좁히거나 "좁히지 않음" 줄을 붙이던 것 모두 main 의 전체 표."""

    HOSTS = (
        # N-1: "됐어/돼" said of the name (QA r9's twelve lines and the brief's six)
        "esx08 은 됐어, 호스트 업타임 알려줘", "호스트 업타임 알려줘, esx08 은 됐어", "esx08 호스트는 확인 됐어, 업타임 알려줘",
        "esx08 은 돼, 호스트 업타임 보여줘", "esx08 호스트 안 돼 업타임 알려줘", "esx08 호스트는 됐어. 업타임 보여줘",
        "esx08 은 확인 됐어 호스트 업타임 좀", "esx08 호스트 업타임은 됐어", "esx08 됐어 호스트 업타임",
        "esx08 호스트는 확인 됐어. 호스트 업타임 좀", "esx08 호스트 됐어 호스트 업타임 알려줘", "ks-mgmt-cl01 은 됐어, 호스트 업타임 알려줘",
        "esx08 호스트는 확인 중, 업타임 알려줘", "esx08 은 봐줘, 호스트 업타임 알려줘", "esx08 호스트 체크 해제, 업타임 알려줘",
        "esx08 호스트 업타임은 봐줘", "esx08 호스트는 됐고 업타임 알려줘", "esx08 은 됐으니 호스트 업타임",
        "esx08 호스트 업타임 얼마나 됐어", "esx08 호스트 업타임 며칠 됐어", "esx08 호스트 업타임 얼마 돼?", "esx08 호스트 업타임 몇 일 됐어",
        "esx08 호스트 업타임 어떻게 돼?", "esx08 호스트 업타임 현재값",
        # N-2: a "!" or "~" before the name, and trailing marks
        "!esx08 호스트 업타임", "~esx08 호스트 업타임", "！esx08 호스트 업타임", "호스트 업타임 !esx08", "esx08 호스트 업타임?!",
        "esx08 호스트 업타임 !", "esx08 호스트 업타임~", "(esx08 호스트 업타임)",
        # N-3: common asking words, a scope restated
        "esx08 호스트 업타임 확인해 줘", "esx08 호스트 업타임 확인해줘요", "esx08 호스트 업타임 확인해요", "esx08 호스트 업타임 며칠째야",
        "esx08 호스트 업타임 며칠째", "esx08 호스트 업타임 좀 봐줘", "esx08 호스트 업타임 체크", "esx08 호스트 업타임 몇 일이야",
        "what's the uptime of esx08 host", "get esx08 host uptime", "can you show esx08 host uptime", "could you show esx08 host uptime",
        "ks-mgmt-cl01 호스트들 업타임", "ks-mgmt-cl01 의 모든 호스트 업타임", "ks-mgmt-cl01 에 속한 호스트 업타임",
        "ks-mgmt-cl01 소속 호스트 업타임", "ks-mgmt-cl01 전체 호스트 업타임")
    # A count with no order is not cut by shape() and says so -- the same line as main (main: whole, the same line).
    NOT_CUT = ("ks-mgmt-cl01 호스트 업타임 상위 3대", "esx08 호스트 VM 업타임 상위 2개", "esx08 호스트 0대 업타임")

    def test_the_whole_host_table(self):
        for q in self.HOSTS:
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(rows(out), ALL)
                self.assertEqual(first_line(out), "호스트 3개의 System Uptime입니다.")
                self.assertEqual(uptime_keys(out), [])
        for q in self.NOT_CUT:
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(rows(out), ALL)
                self.assertIn("긴·짧은 순서를 읽지 못해 자르지 않음(order not read, not cut).", first_line(out))
                self.assertEqual(uptime_keys(out), [])

    def test_a_scope_with_an_order_is_the_whole_fleet_in_order(self):
        out = ask("ks-mgmt-cl01 의 VM 중에서 업타임 긴 순")
        self.assertEqual(rows(out), ["app-uptime", "bvx-mcp", "ks-ops", "prod-db", "ks-vsp-d229f", "old-off", "esx10",
                                     "no-data", "web-01", "brcm-mcp-photon5-build"])
        self.assertEqual(uptime_keys(out), ["uptime_order", "uptime_unread"])


class TestAsWellAsIsReadAsOnMain(unittest.TestCase):
    """N-4 withdrawn (QA r10 decision 1): r9's `말고(?!도)` cost the ranking route main's refusal ("esx08 말고도 메모리
    사용률 높은 VM" ranked esx08's VMs, R10-1), so "말고" matches inside "말고도" again, as on main. Reading "말고도"
    properly is a follow-up for the three routes together. / 9회차 N-4 철회 -- "말고" 는 main 그대로 "말고도" 안에서도 맞는다."""

    def test_it_is_read_as_on_main(self):
        self.assertEqual(scope.excluded("esx08 말고도 esx09 호스트 업타임"), ["esx08"])
        self.assertEqual(scope.excluded("esx08 말고 esx09 호스트 업타임"), ["esx08"])

    def test_the_uptime_table_is_mains(self):
        # The uptime table applies no exclusion since the r12 decision (R12-1): main's whole table, nothing said, for
        # "말고도" with a name after it or not. (e3a679f-e21b33c took esx08 out; be4e8ae said esx09 was not read.)
        every_vm = ["app-uptime", "brcm-mcp-photon5-build", "bvx-mcp", "esx10", "ks-ops", "ks-vsp-d229f", "no-data",
                    "old-off", "prod-db", "web-01"]
        for q, want in (("esx08 말고도 esx09 호스트 업타임", ALL), ("esx08 말고도 VM 업타임", every_vm)):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(rows(out), want)
                self.assertEqual(uptime_keys(out), [])
                self.assertNotIn("제외", first_line(out))


class TestEveryLabelIsJudged(unittest.TestCase):
    """N-6: a sentence QA labelled twice is judged by both labels, not overwritten by the first target."""

    def test_a_forbidding_label_elsewhere_is_applied(self):
        lines = {e["line"]: e for e in load()}
        # 83 is "목표:esx09 하나", 558 "막음:제외(뺄 것만 표 금지)": a table of esx08 alone breaks 558's label on both lines.
        alone = {"reply": "호스트 1개의 System Uptime입니다.\n| 이름 | Uptime |\n| esx08.rainbow.lab | 77일 |"}
        self.assertIn("목표:esx09 하나", lines[83]["labels"])
        self.assertTrue(only_what_was_left_out(lines[83], alone))
        self.assertTrue(only_what_was_left_out(lines[558], alone))

    def test_labels_are_per_lab(self):
        lines = {e["line"]: e for e in load()}
        # "막음:관계 실패 거절" is the REL500 lab's label, not the plain lab's.
        self.assertNotIn("막음:관계 실패 거절", lines[2]["labels"])
        self.assertIn("막음:관계 실패 거절", lines[20]["labels"])


def _clusters(n, hosts=True):
    lab = UptimeLab()
    cl = [T.res(f"k{i}", f"ks-prod-cl{i:03d}", "ClusterComputeResource") for i in range(n)]
    hs = [T.res(f"kh{i}", f"esxp{i:03d}.prod.lab", "HostSystem") for i in range(n)]
    lab.kinds["ClusterComputeResource"] = lab.kinds["ClusterComputeResource"] + cl
    if hosts:
        lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + hs
    for i in range(n):
        lab.children[f"k{i}"] = [hs[i]] if hosts else []
    lab.SECONDS = dict(UptimeLab.SECONDS, **{f"kh{i}": (i + 1) * 86400.0 for i in range(n)})
    return lab, [c["resourceKey"]["name"] for c in cl]


class TestManyScopesNamedIsMainsTable(unittest.TestCase):
    """Codex P2 (tools.py L1405) cut a long scope label; with no scope read since decision 4 there is no label -- 80
    clusters named are main's whole table, fitted under the cap with nothing about the names."""

    def test_no_scope_and_under_the_cap(self):
        lab, names = _clusters(80)
        out = ask_uptime(", ".join(names) + " 호스트 업타임", lab)
        self.assertTrue(first_line(out).startswith("호스트 83개의 System Uptime입니다."), first_line(out))
        self.assertFalse([k for k in out["used"] if k in NARROWING_KEYS])
        self.assertNotIn("범위", first_line(out))
        self.assertLessEqual(T.wire_len(out), 2800)
        self.assertNotIn(names[0], json.dumps(out["used"], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
