"""158 의 두 번째 스위프(12-29, #1195) Ops 물음: 할당된 클럭·이름 순의 표를 순위로, 시각 하나는 그 한 시간으로, 말로 쓴 시간, 이름 없는 지시어.
The Ops questions of the second sweep (158, 12-29): rankings answered with a clock or a name-ordered table, one hour said, a length in words, a pointer with no name."""
import asyncio
import datetime
import inspect
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_capacity_trend as lab  # noqa: E402
import test_ds_followups as F  # noqa: E402
import test_sweep_s1_ops_1229 as S  # noqa: E402
from product_mcp import asked_shapes as shapes  # noqa: E402
from product_mcp import paging  # noqa: E402
from product_mcp.tools import wire_len  # noqa: E402

KST = datetime.timezone(datetime.timedelta(hours=9))
NOW = datetime.datetime(2026, 12, 29, 1, 42, tzinfo=KST)
MS, HOUR = int(NOW.timestamp() * 1000), 3_600_000
CLOCK, LAT, HOT = "cpu|speed", "virtualDisk:Aggregate of all instances|totalLatency", "gpu|temperature"
STATS = [(CLOCK, "CPU|CPU", "Hz"), ("mem|usage_average", "Memory|Usage", "%"), ("virtualDisk|latency", "Virtual Disk|Read Latency", "ms"), (HOT, "GPU|Temperature", "Celsius")]


class Lab(S.Lab):
    LATEST = dict(S.Lab.LATEST, **{CLOCK: {v["identifier"]: 9599998644.0 for v in [*S.VMS, *S.HOSTS]}, LAT: {"v1": 0.0, "v4": 2.0}, HOT: {"h8": 66.0}, "net|usage_average": {"v1": 5.0, "v3": 900.0},
                                   "virtualDisk|latency": {"v0": 0.0, "v4": 2.0}, "cpu|capacity_usagepct_average": {"h8": 42.0, "h10": 116.0}})
    CHILDREN = {"h10": [S.VMS[1], S.VMS[3]]}

    def __init__(self):
        super().__init__()
        self.asked = []

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        if "/relationships" in path:
            return 200, {"resourceList": self.CHILDREN.get(path.split("/resources/")[1].split("/")[0], []) if "children" in path.lower() else []}, {}
        if path.endswith("/stats") or path.endswith("/stats/query"):
            q = prepared.query or {}
            body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) and prepared.body else prepared.body or {}
            begin, end = int(q.get("begin") or body.get("begin")), int(q.get("end") or body.get("end"))
            self.asked.append((begin, end))
            key = q.get("statKey") or body.get("statKey")
            key = key[0] if isinstance(key, list) else key
            rids = body.get("resourceId") or [path.split("/resources/")[1].split("/")[0]]
            step = 300_000 if end - begin <= 26 * HOUR else 6 * HOUR
            ts = list(range(begin + step, end + 1, step))
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": key}, "timestamps": ts, "data": [50.0 + i % 3 for i in range(len(ts))]}]}} for r in rids]}, {}
        return await super().send(prepared)


def run(q, name="", tool="", client=Lab, cap=0, **args):
    made = []

    def build():
        made.append(client())
        return made[-1]
    with mock.patch.object(S, "STATS", STATS), mock.patch("time.time", return_value=MS / 1000):
        return S.ask(q, name, tool=tool, client=build, cap=cap, **args), made[-1]


def ask(q, name="", **kw):
    return run(q, name, **kw)[0]


def hours(q, name="", **kw):
    """The hours read, from the first query sent. / 조회한 구간의 시작 시각과 길이."""
    client = run(q, name, **kw)[1]
    begin, end = client.asked[0]
    return datetime.datetime.fromtimestamp(begin / 1000, KST).strftime("%m-%d %H:%M"), round((end - begin) / HOUR, 1)


class TestRankings(unittest.TestCase):
    def test_a_load_is_the_usage_ranking(self):
        for q in ("CPU 부하 심한 VM", "CPU 부하 심한 VM 5개", "CPU 부하가 가장 높은 VM 보여줘"):
            for out in (ask(q), ask(q, "VM"), ask(q, tool="ops_top_n"), ask(q, tool="ops_top_n", kind="VirtualMachine", metric="CPU 부하")):
                self.assertEqual(S.column(out), ["ks-cam", "0.jump", "nested-esx-04a", "nested-esx-02a", "bvx-mcp"], q)
        self.assertEqual(S.column(ask("메모리 부하 심한 VM")), ["0.jump", "bvx-mcp"])
        self.assertEqual(S.column(ask("네트워크 많이 쓰는 VM")), ["bvx-mcp", "0.jump"])

    def test_a_spike_is_said_not_to_be_searched(self):
        for q in ("CPU 튀는 VM 있어?", "CPU 스파이크 있었던 VM", "CPU 사용률 튄 VM"):
            self.assertEqual(S.column(ask(q))[0], "ks-cam", q)
            self.assertIn("갑자기 튄 것을 찾은 것이 아니라", S.first(ask(q)))
        self.assertIn("기간", S.first(ask("CPU 튄 시간 알려줘", "esx10")))
        self.assertIn("튄 시각을 따로 찾은 것이 아니라", S.first(ask("CPU 튄 시간 알려줘", "esx10")))
        out = S.said(ask("점심시간에 CPU 튄 VM 있어?"))
        self.assertNotIn("9599998644", out)
        self.assertIn("찾지 못했습니다", out)
        self.assertIn("9599998644", S.said(ask("VM CPU 클럭 알려줘")))             # the clock said: as before

    def test_a_ranking_by_growth_stays_one(self):
        # They were answered by how much the usage grew; the third review found the ranking of now in its place.
        for q in ("CPU 사용률 급증한 VM", "CPU 사용률 급증한 호스트", "메모리 급증한 VM", "지난 7일 CPU 사용률 오른 VM", "어제 CPU 사용률 급증한 VM 3개", "메모리 갑자기 오른 VM"):
            self.assertIsNone(shapes.load_rank(q), q)
        for q in ("CPU 사용률 급증한 VM", "지난 7일 CPU 사용률 오른 VM", "CPU 급증한 VM", "갑자기 CPU 오른 VM"):
            self.assertIn("변화량(end - start)", S.first(ask(q)), q)
            self.assertNotIn("9599998644", S.said(ask(q)), q)

    def test_no_pattern_goes_back_over_blanks(self):
        blanks = " " * 1000
        for q in ("어제 3시에" + blanks + "esx10 CPU 와", "CPU 부하" + blanks + "x", "VM 디스크" + blanks + "x", "esx10 VM" + blanks + "x", "이 VM" + blanks + "x", "만료된 인증서" + " 있어" * 300 + "x", "NSX" + blanks + "x",
                  "esx10 " * 200, "a-" * 500 + " 인증서 만료일", "VM," * 300 + "알림 빼고"):
            for name, read in vars(shapes).items():
                if inspect.isfunction(read) and read.__module__ == shapes.__name__ and not name.startswith("_"):
                    began = time.process_time()
                    read(q)
                    self.assertLess(time.process_time() - began, 1.0, (name, q[:12]))

    def test_latency_without_a_count(self):
        for q in ("디스크 지연 높은 VM", "디스크 지연 있는 VM 찾아줘", "스토리지 지연 높은 VM"):
            self.assertEqual(S.column(ask(q)), ["ks-cam", "0.jump"], q)
        # No value under the ranked key: the table there was stays. / 순위의 키에 값이 없으면 보이던 표 그대로.
        bare = type("Bare", (Lab,), {"LATEST": {k: v for k, v in Lab.LATEST.items() if k != LAT}})
        with mock.patch.object(shapes, "load_rank", return_value=None):
            before = ask("디스크 지연 높은 VM", client=bare)
        self.assertEqual(S.said(ask("디스크 지연 높은 VM", client=bare)), S.said(before))
        self.assertIn("Read Latency", S.first(ask("디스크 지연 높은 VM 5개", client=bare)))

    def test_another_sentence_is_not_taken(self):
        for q in ("CPU 부하 심한 VM 포함 전체 VM", "디스크 지연 높거나 CPU 높은 VM", "네트워크 많이 쓰는 VM 전체", "곧 CPU 부하 심해질 VM", "CPU 부하 심한 VM 말고", "CPU 부하 심한 이유", "CPU 부하 심한 VM 5개 이상", "esx08 에서 CPU 부하 심한 VM", "CPU 부하 심한 VM 재부팅해줘", "CPU 부하 낮은 VM", "CPU 튄 VM 알림", "CPU 튀는 VM 원인", "디스크 지연 없는 VM",
                  "디스크 지연 10ms 넘는 VM", "네트워크 지연 높은 VM", "디스크 지연 높은 VM 추이", "디스크 지연 높은 데이터스토어", "네트워크 많이 쓰는 이유", "CPU 많이 쓰는 VM", "네트워크 적게 쓰는 VM", "읽기 지연 높은 호스트"):
            self.assertIsNone(shapes.load_rank(q), q)


class TestTimes(unittest.TestCase):
    def test_one_hour_said_is_that_hour(self):
        for q, name in (("어제 오후 3시에 esx10 CPU 얼마였어?", ""), ("어제 오후 3시에 esx10 CPU 얼마였어?", "esx10"), ("어제 15시 esx10 CPU 사용률", ""), ("esx10 어제 오후 3시 CPU 사용률은?", ""), ("어제 오후 3시에 메모리", "esx08"), ("어제 오후 3시에 bvx-mcp CPU", "")):
            self.assertEqual(hours(q, name), ("12-28 15:00", 1.0), (q, name))
        self.assertIn("2026-12-28 15:00 ~ 2026-12-28 16:00 KST", S.first(ask("어제 오후 3시에 esx10 CPU 얼마였어?")))
        self.assertEqual(hours("어제 오후 3시에 esx10 CPU 얼마였어?", tool="ops_get_metric", metric="CPU 사용률"), ("12-28 15:00", 1.0))

    def test_one_at_night_is_not_the_afternoon(self):
        self.assertEqual(hours("어제 밤 1시에 esx10 CPU 사용률"), ("12-29 01:00", 0.7))
        self.assertEqual(hours("어제 밤 11시에 esx10 CPU 사용률"), ("12-28 23:00", 1.0))

    def test_since_an_hour_is_until_now(self):
        for q in ("어제 오후 3시부터 esx10 CPU 사용률", "어제 오후 3시 이후 esx10 CPU 사용률 추이", "어제 15시부터 지금까지 esx10 CPU 사용률"):
            self.assertEqual(hours(q), ("12-28 15:00", 10.7), q)
        for q in ("어제 3시 배포 이후 esx10 CPU", "어제 18시 뒤 esx10 CPU", "어제 오후 3시부터 4시까지 esx10 CPU", "어제 15시에 뜬 알림", "어제 오후 3시에 esx10 이랑 esx09 CPU", "어제 9시 30분에 esx10 CPU", "어제 오후 3시 말고 esx10 CPU 사용률", "어제 오후 3시나 4시에 esx10 CPU"):
            self.assertEqual(shapes.at_hour(q), "", q)

    def test_a_length_in_words_is_the_digits(self):
        for words, digits in (("지난 한 시간 동안 뜬 알림", "지난 1시간 동안 뜬 알림"), ("최근 두 시간 알림", "최근 2시간 알림"), ("alerts in the last hour", "alerts in the last 1 hours"), ("alerts in the past two hours", "alerts in the past 2 hours")):
            self.assertEqual(shapes.in_digits(words), digits)
            for name in ("", "esx10"):
                self.assertEqual(S.said(ask(words, name)), S.said(ask(digits, name)), words)
        self.assertRegex(S.first(ask("지난 한 시간 동안 뜬 알림")), r"^12-29 00:42 ~ 12-29 01:42 KST 알람 0건입니다")
        self.assertIn("진행 중 CRITICAL", S.said(ask("지난 한 시간 동안 뜬 알림")))
        for q in ("지난 한 시간마다 뜬 알림", "최근 두 시간대 알림", "하루 한 번 뜨는 알림", "지난 한 시간 단위 알림", "한 시간 걸리는 작업", "지난 한 시간 말고 알림", "지난 한 시간 이상 뜬 알림", "지난 한 시간이랑 최근 두 시간 알림", "지난 한 시간에 비해 늘어난 알림", "지난 한 시간 포함 전체 알림",
                  "지난 두 시간 전 알림", "'지난 한 시간' 알림", "alerts every hour", "alerts except the last hour", "the last hour of yesterday", "지난 한 주 알림"):
            self.assertEqual(shapes.in_digits(q), q)


class TestPointersAndNames(unittest.TestCase):
    def test_which_one_is_asked_back(self):
        for q in ("이 VM CPU 사용률은?", "그 VM 메모리 사용률은?", "이 VM 메모리 추이", "이 VM CPU 사용률 지난 7일 추이", "그 호스트 메모리는 얼마야?"):
            for name in ("", "이 VM"):
                self.assertTrue(S.said(ask(q, name)).startswith("어느 "), (q, name))
        self.assertIn("bvx-mcp", S.first(ask("이 VM CPU 사용률은?", "bvx-mcp")))
        for q in ("이 VM 말고 다른 VM CPU 사용률", "이 VM 포함 전체 VM CPU 사용률", "이 VM 들 CPU 사용률", "이 VM들 메모리 사용률", "esx08 이 VM CPU 사용률", "VM CPU 사용률", "이 VM 알림 있어?", "그 VM 목록"):
            self.assertEqual(shapes.points_at(q), "", q)

    def test_the_place(self):
        out = ask("거기 알림 있어?")
        self.assertRegex(S.first(out), r"^알림\(Alerts\) 진행 중\(ACTIVE\) 10건.*'거기' 가 어디인지 읽지 못해")
        self.assertEqual(len(S.column(out)), len(S.column(ask("알림 있어?"))))

    def test_the_vms_of_one_host(self):
        out = ask("esx10 VM 목록이랑 메모리 사용률")
        self.assertEqual(S.column(out), ["0.jump", "bvx-mcp"])
        self.assertIn("범위(scope): esx10", S.first(out))
        alone = type("Alone", (Lab,), {"CHILDREN": {}})
        self.assertIn("범위로 거르지 않았습니다", S.first(ask("esx10 VM 목록이랑 메모리 사용률", client=alone)))
        self.assertEqual(len(S.column(ask("esx10 VM 목록이랑 메모리 사용률", client=alone))), len(S.VMS))
        self.assertEqual(len(S.column(ask("VM 목록이랑 메모리 사용률"))), len(S.VMS))
        for q in ("esx10 에 있는 VM 메모리 사용률", "esx10 의 VM 목록과 메모리 사용률", "esx10 VM 메모리 사용률 보여줘"):
            self.assertEqual(S.column(ask(q)), ["0.jump", "bvx-mcp"], q)
        # The VMs of esx10 alone came out for these (the third review): the whole table, as before, and it is said. / 이 문장들에 esx10 의 VM 만 나왔다.
        for q in ("esx10 포함 VM 메모리 사용률", "esx10 빼고 VM 메모리 사용률", "esx10 VM 말고 다른 VM 메모리 사용률", "esx10 VM 제외하고 VM 메모리 사용률", "esx10 뿐 아니라 전체 VM 메모리 사용률", "esx10 을 비롯해 VM 메모리 사용률", "esx10 에 없는 VM 메모리 사용률",
                  "esx10 으로 옮길 VM 메모리 사용률"):
            self.assertEqual(len(S.column(ask(q))), len(S.VMS), q)
            self.assertIn("거르지 않았습니다", S.first(ask(q)), q)

    def test_fine_is_the_alerts_and_no_verdict(self):
        for name in ("", "esx10"):
            line = S.first(ask("esx10 괜찮아?", name))
            self.assertTrue(line.startswith("대상(object) 'esx10' 알람 2건"), line)
            self.assertIn("괜찮은지를 판정한 것이 아니라", line)
        self.assertTrue(S.first(ask("bvx-mcp 괜찮아?")).startswith("대상(object) 'bvx-mcp' 알람 1건"))
        for q in ("ks-mgmt-cl01 호스트 괜찮아?", "esx10 꺼도 괜찮아?", "esx10 재부팅해도 괜찮아?", "인프라 상태 괜찮아?", "esx10 CPU 괜찮아?"):
            self.assertEqual(shapes.fine(q), "", q)

    def test_the_gpus_temperature_is_said_to_be_the_gpus(self):
        out = ask("호스트 온도 높은 데 있어?")
        self.assertIn("66.0", S.said(out))
        self.assertIn("GPU 의 온도입니다", S.first(out))

    def test_the_cap(self):
        for q in ("CPU 튀는 VM 있어?", "거기 알림 있어?", "esx10 괜찮아?", "esx10 VM 목록이랑 메모리 사용률", "지난 한 시간 동안 뜬 알림"):
            for cap in (1000, 1500):
                self.assertLessEqual(wire_len(ask(q, cap=cap)), cap, (q, cap))


if __name__ == "__main__":
    unittest.main()
