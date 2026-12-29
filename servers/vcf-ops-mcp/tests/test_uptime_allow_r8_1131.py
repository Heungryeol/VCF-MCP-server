"""#1131 업타임 표 코퍼스의 불변식과 전 줄 고정 -- 관리자 결정 4(12-20)와 12·13회차 결정(12-20) 뒤.

8회차는 막는 말 목록 밖의 제외 말 53줄이 뺄 것만의 표를 냈고(P2-1), 업타임 낱말 뒤의 VM 곁말 7줄이 종류를 VM 으로 뒤집었다(P2-2).
8~11회차의 허용 목록도 회차마다 새 P2 를 냈고, 결정 4 가 범위·대상 좁히기와 종류 다시 읽기를 껐다. 남겨 둔 읽은 제외의 적용은
12회차 R12-1(부정·다른 절·물음·명사로 쓴 제외 낱말에도 행을 지움, 30줄)로 껐다. 마지막 남은 이름 속 업타임 낱말(uptime.said)도
13회차 R13-1("vm-uptime 보여줘"·"VM_uptime 조회" 처럼 업타임 낱말이 다른 낱말에 붙은 꼴을 이름으로 지움, 11줄)로 뺐다 -- 업타임 표는
예외 없이 main 의 표 그대로다("app-uptime VM 조회" 는 main 에서도 틀리는 기존 결함이고 후속 행이다).

이 파일이 지키는 것(QA 코퍼스 1,374줄 중 주석을 뺀 1,346줄 전체, QA 의 run8 랩):
- 업타임 표 줄은 main(951a792)과 같다: main 이나 이 판의 답이 업타임 표인 줄은 상태·행·used 의 uptime 키·첫 줄이 main 과 글자까지
  같다. 예외는 없다.
- "뺄 것만 담긴 표" 0, "main 보다 틀린 종류" 0 -- QA 가 줄마다 적은 기대로 본다(위 불변식이 지키면 저절로 0 이다).
- 전 줄의 답(상태·표의 행·used 의 uptime 키·첫 줄)을 고정한다 -- uptime_corpus_1131.tsv. 업타임 표가 아닌 줄(순위·capacity
  거절, O-58, 끊김 꼬리)은 이 PR 의 답이고, main 과 다르면 그 답을 main 칸에 적어 둔다.

The #1131 corpus invariants and every line pinned, after admin decision 4 and the r12/r13 decisions turned the uptime
table's scope, target and exclusion narrowing and its name-word guard (uptime.said, QA r13 R13-1) off: an uptime-table
line answers exactly as main (951a792), with no exception.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uptime_allow_r8_1131
"""
import asyncio
import json
import os
import re
import unittest

import test_scope_trend as T
from product_mcp import paging
from product_mcp.config import Config
from product_mcp.spec_index import ApiIndex
from product_mcp.tools import ToolService

CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uptime_corpus_1131.tsv")
UP = {"key": "sys|uptime_latest", "name": "System|Uptime", "unit": "Second(s)"}


class CorpusLab(T.Lab):
    """QA's r8 lab (r1131 r8q/tools/run8.py), variant by variant: U is the plain lab; BAK, LET, DOM2, DUP, MEM, BIG,
    DSVM and REL500 add the host, VM, value or failure a corpus line is about."""

    def __init__(self, variant="U"):
        super().__init__()
        self.variant = variant
        self.SECONDS = {"h1": 77 * 86400.0, "h2": 82 * 86400.0, "h3": 40 * 86400.0, "v1": 5 * 86400.0, "v2": 9 * 86400.0,
                        "v3": 2 * 86400.0, "v4": 100.0, "v5": 7.0, "v7": 3 * 86400.0, "v8": 60.0, "v10": 33 * 86400.0,
                        "v11": 5.0, "h4": 31 * 86400.0}
        vm = self.kinds["VirtualMachine"]
        vm += [T.res("v8", "esx10", "VirtualMachine"), T.res("v10", "app-uptime", "VirtualMachine"),
               T.res("v11", "ks-mgmt-cl01-ds-vsan01" if variant == "DSVM" else "web-01", "VirtualMachine")]
        self.vms["h3"] = self.vms["h3"] + [vm[-3], vm[-2], vm[-1]]
        self.children["h3"] = self.vms["h3"]
        self.kinds["Datastore"] = [T.res("d1", "ks-mgmt-cl01-ds-vsan01", "Datastore"), T.res("d2", "esx09-local", "Datastore")]
        self.children["d1"] = self.vms["h1"]
        if variant == "LET":
            h4 = T.res("h4", "gpuhost", "HostSystem")
            self.kinds["HostSystem"] = self.kinds["HostSystem"] + [h4]
            self.children["c2"] = self.children["c2"] + [h4]
        if variant == "BAK":
            h5 = T.res("h5", "esx08-backup.rainbow.lab", "HostSystem")
            self.kinds["HostSystem"] = self.kinds["HostSystem"] + [h5]
            self.children["c1"] = self.children["c1"] + [h5]
            self.SECONDS["h5"] = 12 * 86400.0
        if variant in ("DOM2", "DUP"):
            h6 = T.res("h6", "esx08.other.lab" if variant == "DOM2" else "esx08.rainbow.lab", "HostSystem")
            self.kinds["HostSystem"] = self.kinds["HostSystem"] + [h6]
            self.children["c2"] = self.children["c2"] + [h6]
            self.children["h6"] = []
            self.SECONDS["h6"] = 15 * 86400.0
        if variant == "MEM":
            self.latest["mem|usage_average"] = {"v1": 10.0, "v2": 80.0, "v3": 50.0, "v7": 20.0, "h1": 61.0, "h2": 33.0, "h3": 44.0}
            self.latest["cpu|usage_average"].update({"h1": 12.0, "h2": 55.0, "h3": 70.0})
        if variant == "BIG":
            hs = [T.res(f"b{i}", f"esx{i:03d}.big.lab", "HostSystem") for i in range(64)]
            self.kinds["ClusterComputeResource"].append(T.res("cb", "ks-big-cl01", "ClusterComputeResource"))
            self.children["cb"] = hs
            self.kinds["HostSystem"] = self.kinds["HostSystem"] + hs
            for i, h in enumerate(hs):
                vv = [T.res(f"bv{i}_{j}", f"big-vm-{i:03d}-{j:02d}", "VirtualMachine") for j in range(25)]
                self.children[h["identifier"]] = vv
                self.kinds["VirtualMachine"] = self.kinds["VirtualMachine"] + vv
                self.SECONDS[h["identifier"]] = (i + 1) * 86400.0
                for j, v in enumerate(vv):
                    self.SECONDS[v["identifier"]] = (i * 25 + j) * 3600.0

    async def send(self, prepared):
        url = str(prepared.url)
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        if self.variant == "REL500" and "/relationships/" in url:
            self.calls.append(url)
            return 500, {"message": "boom"}, {}
        if "/resourcekinds/" in url and url.split("?")[0].endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [{"key": "cpu|usage_average", "name": "CPU|Usage", "unit": "%"},
                                                    {"key": "mem|usage_average", "name": "Memory|Usage", "unit": "%"},
                                                    dict(UP)]}, {}
        if "/resourcekinds/" in url:
            return 200, {"resourceTypeAttributes": []}, {}
        if "stats/latest/query" in url and body.get("statKey") == [UP["key"]]:
            self.calls.append(url)
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": UP["key"]},
                                                                            "data": [self.SECONDS[r]]}]}}
                                    for r in body["resourceId"] if r in self.SECONDS]}, {}
        return await super().send(prepared)


_INDEX = []


def ask(q, variant="U"):
    """One corpus line in a fresh service and lab. The spec index is built once: it is read-only after add_spec, and
    building it per line took three quarters of the run. / 줄마다 새 서비스·랩, 명세 색인만 한 번."""
    if not _INDEX:
        index = ApiIndex()
        with open(T.SPEC_PATH, encoding="utf-8") as fh:
            index.add_spec(json.load(fh), "vcf-ops")
        _INDEX.append(index)
    paging.clear()
    svc = ToolService(Config(api_host="ops", api_user="u", api_password="p", max_response_chars=2800),
                      _INDEX[0], CorpusLab(variant))
    return asyncio.run(svc.query(request=q, name="")) or {}


def rows(out):
    return [ln.split(" | ")[0].lstrip("| ") for ln in str(out.get("reply", "")).splitlines()
            if ln.startswith("| ") and not ln.startswith("| 이름") and not ln.startswith("|---")]


def status(out):
    return "reply" if out.get("reply") else (out.get("error") or ("suggested" if out.get("suggested_reply") else "raw"))


def first_line(out):
    head = str(out.get("reply") or out.get("suggested_reply") or "").splitlines()
    return head[0] if head else ""


_UPTIME_HEAD = re.compile(r"^(호스트|가상 머신) \d+개의 System Uptime입니다\.")


def table_kind(out):
    """The kind of the uptime table, "H" or "V", or "" for any other answer -- a ranking's "가상 머신 …" head is no
    uptime table (O-58's rankings start so). / 업타임 표의 종류."""
    m = _UPTIME_HEAD.match(first_line(out) if out.get("reply") else "")
    return "" if not m else ("H" if m.group(1) == "호스트" else "V")


def uptime_keys(out):
    return sorted(k for k in (out.get("used") or {}) if k.startswith("uptime"))


def load():
    """Corpus lines: dict(line, q, lab, label, labels, main, main_kind, main_rows, main_names, pin) -- main and pin are
    (status, rows, keys, first), main's (951a792) and this branch's; `labels` is every label QA gave the same sentence.
    A main field "=" means main answers as the pin. / 코퍼스 줄 -- main 칸의 "=" 는 고정과 같은 답."""
    out = []
    with open(CORPUS, encoding="utf-8") as fh:
        for raw in fh:
            if raw.startswith("#") or not raw.strip():
                continue
            f = raw.rstrip("\n").split("\t")
            pin = (f[8], [r for r in f[9].split(",") if r], [k for k in f[10].split(",") if k], f[11])
            main = pin if f[4] == "=" else (f[4], [r for r in f[5].split(",") if r], [k for k in f[6].split(",") if k], f[7])
            kind = table_kind({"reply": main[3]}) if main[0] == "reply" else ""
            out.append(dict(line=int(f[0]), q=f[1], lab=f[2], label=f[3], main=main, main_kind=kind or "-",
                            main_rows=len(main[1]) if kind else None, main_names=main[1] if kind else [], pin=pin))
    # A sentence QA labelled more than once (in the same lab -- "막음:관계 실패 거절" is the REL500 lab's) is judged by
    # every label (#1131 QA r9 N-6). Overwriting them with the first target label hid a "막음" one: "esx08 말고 esx09
    # 호스트 업타임" is "목표:esx09 하나" at 83 and "막음:제외(뺄 것만 표 금지)" at 558, and the table of esx08 alone
    # passed the judge at 558.
    # 같은 문장·같은 랩의 라벨은 모두 적용한다 -- 첫 목표 라벨로 덮으면 다른 줄의 "막음" 판정이 사라졌다.
    labels: dict = {}
    for e in out:
        same = labels.setdefault((e["q"], e["lab"]), [])
        if e["label"] not in same:
            same.append(e["label"])
    for e in out:
        e["labels"] = labels[(e["q"], e["lab"])]
    return out


# QA's label says the line must not answer with only what was to be left out: "막음…", or a target that takes
# something out ("esx08 빠짐", "둘 뺌", "제외…", "숨김"). "안 뺌" (does not take out) is no such label.
_FORBID = re.compile(r"뺄|빠짐|(?<!안 )뺌|제외|숨김")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]*\d[A-Za-z0-9_.\-]*")


def _forbids(label):
    return label.startswith("막음") or bool(_FORBID.search(label))


def only_what_was_left_out(e, out):
    """The table holds only what the sentence said to leave out: one of QA's labels for the sentence forbids it, the
    table is narrowed (fewer rows than main's, no "not narrowed" and no read exclusion applied), and its rows are names
    the sentence said or the scope it read. / 뺄 것만 담긴 표 -- 그 문장의 라벨 가운데 하나라도 금지하면."""
    if not any(_forbids(label) for label in e.get("labels") or [e["label"]]):
        return False
    got, keys = rows(out), uptime_keys(out)
    if not got or e["main_rows"] is None or len(got) >= e["main_rows"]:
        return False
    # A read exclusion applied, or not applied and said, is not "only what was left out" (r8 also let its "not
    # narrowed" line pass; that line went with the narrowing).
    if "uptime_exclusion_unread" in keys or "uptime_excluded" in keys:
        return False
    said = {t.lower().split(".")[0] for t in _NAME.findall(e["q"])}
    return {r.lower().split(".")[0] for r in got} <= said or "uptime_scope" in keys


def kind_worse_than_main(e, out):
    """The table's kind differs from main's where one of QA's labels for the sentence holds main's answer ("main…") or
    speaks of the kind ("…종류…"), and none of them names the new kind. When the sentence has target labels ("목표…"),
    they are the ones judged -- a target is QA's expectation of the answer, kind included: "esx08 호스트 VM 업타임" is
    "main(이웃)" at 668 (before the r8 decision 2 re-read the kind after a scope phrase) and "목표:범위" at 600 -- the
    VMs on esx08, which the r8 tests pin. Every target label is judged, not the first one only. The "막음" judge above
    has no such rule: any one label forbidding is enough.
    / main 보다 틀린 종류 -- 같은 문장에 목표 라벨이 있으면 목표 라벨 모두로 본다(막음 판정은 하나라도 금지하면 적용)."""
    new = table_kind(out)
    if not new or not e["main_kind"] or new == e["main_kind"]:
        return False
    labels = e.get("labels") or [e["label"]]
    labels = [label for label in labels if label.startswith("목표")] or labels
    judged = any(label.startswith("main") or "종류" in label for label in labels)
    named = any(("VM" if new == "V" else "호스트") in label or "물은 종류" in label for label in labels)
    return judged and not named


def answer(out):
    return (status(out), rows(out), uptime_keys(out), first_line(out))


def not_mains(e, out):
    """What the r12 and r13 decisions forbid, or "": a line where main (951a792) or this answer is an uptime table and
    the answer is not main's to the letter (status, rows, uptime keys, first line). No exception: r12 let an uptime word
    inside a name (uptime.said) answer no table, and that guard took words joined to the uptime word ("vm-uptime",
    "VM_uptime", "sys|uptime_latest") for names (QA r13 R13-1). Rows, not only their count: R12-1 kept the count of a
    row or two short of main's.
    / 12·13회차 결정이 금지하는 것: 업타임 표 줄인데 main 과 글자까지 같지 않은 답 -- 예외 없음."""
    got = answer(out)
    mains_table = e["main"][0] == "reply" and bool(table_kind({"reply": e["main"][3]}))
    if not mains_table and not table_kind(out):
        return ""
    return "" if got == e["main"] else f"{got} is not main's {e['main']}"


# #1179 (manager decision 12-23): two lines whose main answer was wrong are no longer main's. They are named here, line and
# sentence, and only the two "as main" checks skip them -- the judges (not_mains, kind_worse_than_main) are unchanged.
# 260: the "vm" inside the name was read as the kind and the unknown name dropped for the whole VM table.
# 619: the trend word sent an uptime sentence to the metric trend route (the host default, CPU usage, on a real appliance).
# 관리자 결정으로 main 과 달라진 두 줄 -- 줄 번호와 문장으로 적고, "main 그대로" 두 검사만 건너뛴다(판정 함수는 그대로).
DECIDED_1179 = {260: "without-vm01 업타임", 619: "esx08 호스트 업타임 추이"}


class TestTheCorpusInvariants(unittest.TestCase):
    """Over all 1,346 corpus lines (rounds 1-13): every uptime-table line is main's answer to the letter, with no
    exception; no table of only what was to be left out and no kind worse than main's follow from it. fa028fe broke
    the second and third on 44 and 7 lines (QA r8 P2-1, P2-2); e21b33c the first on 566 (every scope or target it
    narrowed); be4e8ae on 260 (every exclusion it applied or said, R12-1's 30 lines among them); c1b8970 on its name
    word guard (R13-1's joined words and "app-uptime VM 조회")."""

    @classmethod
    def setUpClass(cls):
        cls.lines = load()
        cls.outs = {e["line"]: ask(e["q"], e["lab"]) for e in cls.lines}

    def test_the_corpus_is_whole(self):
        self.assertEqual(len(self.lines), 1346)   # 1,374 lines less 28 comment lines
        self.assertEqual(sum(1 for e in self.lines if e["pin"]), 1346)

    def test_every_uptime_table_line_is_mains(self):
        bad = [(e["line"], e["q"], why) for e in self.lines if e["line"] not in DECIDED_1179
               for why in [not_mains(e, self.outs[e["line"]])] if why]
        self.assertEqual(bad, [])

    def test_no_line_where_main_has_an_uptime_table_is_unlike_main(self):
        # c1b8970 left three ("app-uptime VM 조회/알려줘", "app-uptime 빼고 VM 조회" -- the name word guard) and R13-1's
        # joined words. Main's table for "app-uptime VM 조회" is main's known defect, a follow-up row.
        unlike = [e["line"] for e in self.lines if e["main_kind"] in ("H", "V") and e["line"] not in DECIDED_1179
                  and answer(self.outs[e["line"]]) != e["main"]]
        self.assertEqual(unlike, [])

    def test_the_lines_decided_in_1179_are_exactly_the_two_named(self):
        # The exemption is these two sentences and nothing else: every other line whose pin differs from main's answer was
        # already so before #1179 and still passes the two checks above unexempted.
        got = {e["line"]: e for e in self.lines if e["line"] in DECIDED_1179}
        self.assertEqual({n: e["q"] for n, e in got.items()}, DECIDED_1179)
        for n, e in got.items():
            with self.subTest(line=n, q=e["q"]):
                self.assertNotEqual(e["pin"], e["main"])                    # the decided answer is not main's
                self.assertEqual(answer(self.outs[n]), e["pin"])
        self.assertEqual(got[260]["pin"][0], "not_found")
        self.assertIn("without-vm01", got[260]["pin"][3])
        self.assertEqual(got[619]["pin"][0], "reply")
        self.assertIn("추이로 보여 주지 않습니다", got[619]["pin"][3])

    def test_the_r13_lines_are_mains_table(self):
        # QA r13 R13-1: the uptime word joined to another by -, _, . or | ("vm-uptime 보여줘", "VM_uptime 조회", "vm_uptime
        # 목록", "sys|uptime_latest VM") and the name word in other cases ("APP-UPTIME VM 조회"); c1b8970 read the
        # joined word as a name and answered all fourteen otherwise than main (a name/state list, no_match,
        # invalid_arguments). Main answers each with its uptime table.
        r13 = set(range(1339, 1353))
        got = {e["line"]: e for e in self.lines if e["line"] in r13}
        self.assertEqual(set(got), r13)
        for e in got.values():
            with self.subTest(line=e["line"], q=e["q"]):
                self.assertIn(e["main_kind"], ("H", "V"))
                self.assertEqual(answer(self.outs[e["line"]]), e["main"])

    def test_the_r12_lines_are_mains(self):
        # QA r12 R12-1: the exclusion word negated, in another clause, asked about or a noun (be4e8ae took esx08 out).
        r12 = set(range(1241, 1253)) | set(range(1254, 1262)) | {1323, 1325, 1326, 1327, 1328, 1331, 1332, 1333, 1334, 409}
        got = [e for e in self.lines if e["line"] in r12]
        self.assertEqual(len(got), 30)
        for e in got:
            with self.subTest(line=e["line"], q=e["q"]):
                self.assertEqual(answer(self.outs[e["line"]]), e["main"])

    def test_no_table_of_only_what_was_left_out(self):
        bad = [(e["line"], e["q"], rows(self.outs[e["line"]])) for e in self.lines if only_what_was_left_out(e, self.outs[e["line"]])]
        self.assertEqual(bad, [])

    def test_no_kind_worse_than_mains(self):
        bad = [(e["line"], e["q"], e["main_kind"], table_kind(self.outs[e["line"]]))
               for e in self.lines if kind_worse_than_main(e, self.outs[e["line"]])]
        self.assertEqual(bad, [])

    def test_every_line_is_pinned(self):
        for e in self.lines:
            out = self.outs[e["line"]]
            with self.subTest(line=e["line"], q=e["q"]):
                self.assertEqual(answer(out), e["pin"])

    def test_the_judges_see_the_r8_failures(self):
        # The two judges on fa028fe's answers (QA r8): "esx08 호스트 걸러내고 업타임" was esx08 alone, "esx08 호스트 업타임,
        # VM 은 상관없어" the VMs of esx08. Built by hand so the judges are tested without the old code.
        lines = {e["line"]: e for e in load()}
        left_out = {"reply": "호스트 1개의 System Uptime입니다.\n| 이름 | Uptime |\n| esx08.rainbow.lab | 77일 |"}
        self.assertTrue(only_what_was_left_out(lines[677], left_out))
        turned = {"reply": "가상 머신 3개의 System Uptime입니다. 범위(Scope): esx08.rainbow.lab\n| bvx-mcp | 1일 |",
                  "used": {"uptime_scope": "esx08.rainbow.lab"}}
        self.assertTrue(kind_worse_than_main(lines[858], turned))
        self.assertTrue(only_what_was_left_out(lines[756], {"reply": "호스트 2개의 System Uptime입니다.\n| esx08.rainbow.lab | 1 |\n"
                                                                    "| esx09.rainbow.lab | 2 |", "used": {"uptime_scope": "ks-mgmt-cl01"}}))

    def test_the_main_judge_sees_be4e8ae_and_e21b33c(self):
        # Built by hand: be4e8ae's answer to R12-1's first line (esx08 out), e21b33c's to a cluster scope, a refusal of
        # main's table, main's own table with a "not applied" line, and c1b8970's name/state list for "app-uptime VM 조회"
        # and for "vm-uptime 보여줘" (R13-1) where main has its uptime table.
        lines = {e["line"]: e for e in load()}
        r12 = {"reply": "호스트 2개의 System Uptime입니다. 제외(Excluded): esx08.rainbow.lab -- 뺀 호스트 1개.\n| 이름 | Uptime |\n"
                        "|---|---|\n| esx09.rainbow.lab | 82일 |\n| esx10.rainbow.lab | 40일 |",
               "used": {"uptime_excluded": ["esx08.rainbow.lab"]}}
        self.assertTrue(not_mains(lines[1241], r12))
        scoped = {"reply": "호스트 2개의 System Uptime입니다. 범위(Scope): ks-mgmt-cl01 의 호스트(관계 조회 기준).\n"
                           "| 이름 | Uptime |\n|---|---|\n| esx08.rainbow.lab | 77일 |\n| esx09.rainbow.lab | 82일 |",
                  "used": {"uptime_scope": "ks-mgmt-cl01"}}
        self.assertTrue(not_mains(lines[2], scoped))
        self.assertTrue(not_mains(lines[2], {"error": "no_match", "suggested_reply": "'esx08' 이름에 맞는 호스트가 2개입니다."}))
        said = {"reply": "호스트 3개의 System Uptime입니다. 제외를 적용하지 않음(exclusion not applied) -- '말고' 을(를) 읽지 못함"
                         "(not read); 전체 호스트.\n| 이름 | Uptime |\n|---|---|\n| esx08.rainbow.lab | 77일 |\n"
                         "| esx09.rainbow.lab | 82일 |\n| esx10.rainbow.lab | 40일 |", "used": {"uptime_exclusion_unread": ["말고"]}}
        self.assertTrue(not_mains(lines[2], said))
        listing = {"reply": "가상 머신 1개입니다.\n| 이름 | 상태 |\n|---|---|\n| app-uptime | 켜짐 |"}
        self.assertTrue(not_mains(lines[86], listing))
        self.assertTrue(not_mains(lines[1339], listing))


class TestTheAllowListSentencesAreMainsTable(unittest.TestCase):
    """The r8 allow list's own cases (the normal targets it narrowed, one word outside it, the kind after the uptime
    word, a kind choice): each is main's answer since decision 4 -- checked against main's code when written."""

    def test_the_whole_table(self):
        hosts = ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"]
        for q in ("esx08 호스트 업타임", "esx08 host uptime", "esx08 호스트의 업타임", "esx08 호스트 업타임 안 나와?",
                  "tell me esx08 host uptime", "what is the uptime of esx08 host", "esx08 호스트 업타임 언제부터",
                  "esx08 호스트 업타임 켜진 지 며칠", "esx08 호스트 업타임 몇 일?", "호스트 esx08 업타임 좀 알려줘",
                  "esx08 호스트 업타임 현재 지금 조회", "esx08, esx09 호스트 업타임", "ks-mgmt-cl01 안 호스트 업타임",
                  "esx08 호스트 업타임 걸러내고", "esx08 host uptime aside", "esx08 호스트 업타임 안 보여", "esx08 호스트도 업타임",
                  "esx08 호스트만 업타임", "esx08 호스트 업타임 - ", "ks-mgmt-cl01 호스트 업타임 열외",
                  "esx08 호스트 업타임, VM 은 상관없어", "esx08 호스트 업타임 알려줘 VM 은 나중에", "esx08 호스트 업타임 보여줘 VM 얘기 아님",
                  "ks-mgmt-cl01 호스트 업타임, VM 은 상관없어", "esx08 호스트의 VM 업타임", "esx08 호스트 VM 업타임 안 나와",
                  "esx08 호스트 안 VM 업타임", "VM 말고 esx08 호스트 업타임", "esx08 호스트 업타임, VM 말고",
                  "esx08 호스트 업타임 VM 은 빼고", "not the VMs, esx08 host uptime"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(rows(out), hosts)
                self.assertEqual(first_line(out), "호스트 3개의 System Uptime입니다.")
                self.assertEqual(uptime_keys(out), [])
        for q in ("esx08 위 VM 업타임", "가상 머신 말고 esx08 호스트 업타임"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(table_kind(out), "V")
                self.assertEqual(len(rows(out)), 10)
                self.assertEqual(uptime_keys(out), [])

    def test_a_read_exclusion_is_mains_table_of_mains_kind(self):
        # main reads "VM uptime excluding esx08 host" as hosts (the longer kind word). be4e8ae took esx08 out of that
        # table; since the r12 decision it is main's whole host table.
        out = ask("VM uptime excluding esx08 host")
        self.assertEqual(table_kind(out), "H")
        self.assertEqual(rows(out), ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"])
        self.assertEqual(uptime_keys(out), [])


if __name__ == "__main__":
    unittest.main()
