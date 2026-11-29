"""독립 리뷰 #447 (11-14) 의 R447-1~3: 모델이 `name` 인자를 넣는 길에서 main 보다 나빠지던 셋.

R447-1. 인자를 낱말로만 읽어 공백·괄호·슬래시가 든 이름이 다른 이름이 됐다 -- `name="vSAN Cluster(ks-mgmt-cl01)"` 이
        "대상 'ks-mgmt-cl01' 알람 0건", `name="VDS-ESX09/10"` 이 "'VDS-ESX09' 이름의 객체 0개".
R447-2. 종류 낱말이 들어 있기만 한 이름을 종류로 읽었다 -- `name="prod-host-a"` 가 "호스트 객체의 알람 4건".
R447-3. 이름 옆 영문 낱말을 전체 알림 이름의 부분 문자열로 찾았다 -- "are there any alerts on esx08?" 가 'are' 조건으로
        WARNING 1건만, "esx08 RED 알림" 이 'red'(redundant), "esx08 high 알림" 이 0건.

2회차(독립 QA #616, 11-14): 위 수정이 새로 만든 넷.
616-1. 대상의 알림에 없는 낱말을 말없이 버렸다 -- "esx08 license 알림 있어?" 가 "대상 'esx08' 알람 2건".
616-2. 종류 낱말 + 군말 인자가 객체 조회로 갔다 -- `name="호스트 알림"` 이 "'호스트 알림' 이름의 객체 0개 -- 전체 알림".
616-3. 맞게 답한 대상의 칩이 `name` 없이 눌리면 다른 대상 -- "지난 7일 prod-host-a 알림 요약은?" 이 호스트 전체.
616-4. 통째로 확인한 이름을 한 번 더 조회했고, 이름 여럿을 든 인자도 통째로 조회했다.
Second round (independent QA on #616): a word the target's alerts lack was dropped silently (616-1), a kind word with
filler went to the object lookup (616-2), a chip of a rightly answered target gave another target once pressed
without `name` (616-3), a name confirmed whole was looked up twice (616-4).

3회차(독립 재QA #616, 11-14): 낱말 목록을 늘리지 않고 규칙 하나로 -- 근거는 "지금 질문의 범위로 읽은, 그 대상의 알림 이름".
616-R2-1. "'memory' 이(가) 든 알림 이름은 없어" 가 읽은 범위(CRITICAL)만 보고 단정했다 -- esx10 의 WARNING 알림에 memory 가 있었다.
616-R2-2. "(…의 알림은 모두 1건)" 의 1 이 심각도로 좁힌 수였다(진행 중은 2건).
616-R2-3. 무시 목록에 더한 군말(count, out …)이 대상의 알림에 실제로 있는 조건을 말없이 지웠다.
616-R2-4. -es 복수형(addresses)과 접두어(part -> partition)에 "없어" 라고 적었다.
616-R2-5. 종류 낱말 + 목록에 없는 군말 인자(`name="호스트의"`)가 "객체 0개 -- 전체 알림".
616-R2-7. 이름 여럿 + 종류 낱말 인자(`name="esx08 esx09 호스트"`)가 통째·나머지 조회로 두 번 헛돌았다.
Third round (independent re-QA on #616): no longer a growing word list but one rule, judged on the target's alert names
as read for the question's scope. The "no alert name holds it" line spoke beyond what was read (R2-1), "N in all" was
a severity-narrowed count (R2-2), filler added to the ignore list removed real filters (R2-3), -es plurals and
prefixes were called absent (R2-4), a kind word with unlisted filler answered "no such object" (R2-5), and several
names beside a kind word cost two wasted lookups (R2-7).

4회차(독립 재QA 3회차 #616, 11-14, 관리자 승인 "좁게 한 번 더"): 셋만.
616-R3-1. 물은 낱말이 그대로 든 알림이 있으면 복수형 알림을 뺐다 -- "esx08 uplink 알림" 이 1건(CRITICAL "… redundant uplinks" 빠짐).
616-R3-3. 군말이 알림 이름의 부분 문자열에 걸렸다 -- "what alerts does esx08 own?" 이 'own'(down) 1건.
616-R3-7. 종류 + 군말 인자(`name="호스트 상태"`)의 호출 수(3 -> 5) -- 조회 없이 종류로 읽는 수정은 616-R4-1 로 되돌렸다.
Fourth round (re-QA round 3, three items only): an alert naming the plural was left out once another held the word as
written (R3-1), filler matched a part of a word (R3-3). The R3-7 change (kind before lookup) was undone: 616-R4-1.

Independent review of #447: three ways the `name`-argument path answered worse than main. The argument was read only
as words (R447-1), a name merely holding a kind word was read as the kind (R447-2), and a Latin word beside the name
was matched as a substring of every alert's name (R447-3).
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.config import Config  # noqa: E402
from product_mcp.spec_index import ApiIndex  # noqa: E402
from product_mcp.tools import ToolService  # noqa: E402
import test_smoke as T  # noqa: E402


def _res(rid, name, kind):
    return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind}}


RESOURCES = [
    _res("h8", "esx08.rainbow.lab", "HostSystem"), _res("h9", "esx09.rainbow.lab", "HostSystem"),
    _res("d8", "esx08-datastore-bay1", "Datastore"),
    _res("c1", "ks-mgmt-cl01", "ClusterComputeResource"),
    _res("vs1", "vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster"),
    _res("vds", "VDS-ESX09/10", "VmwareDistributedVirtualSwitch"),
    _res("hp", "prod-host-a", "HostSystem"), _res("dsn", "nfs-datastore", "Datastore"),
    _res("vh", "web-host-proxy", "VirtualMachine"),
    _res("kv", "운영DB01", "VirtualMachine"), _res("sp", "SQL Prod 01", "VirtualMachine"),
]


def _alert(name, level, rid):
    return {"alertDefinitionName": name, "alertLevel": level, "status": "ACTIVE", "resourceId": rid,
            "startTimeUTC": T._kst_ms(10, 14, 21, 0)}


ALERTS = [
    _alert("NTP Servers are not reachable", "WARNING", "h8"),
    _alert("Host has lost redundant uplinks", "CRITICAL", "h8"),
    _alert("License is about to expire", "WARNING", "h9"),
    _alert("Datastore is running out of disk space", "CRITICAL", "d8"),
    _alert("Ping test between all VMKernel adapters has issues", "CRITICAL", "vs1"),
    _alert("vSAN health alarm", "WARNING", "vs1"),
    _alert("Uplink redundancy lost", "WARNING", "vds"),
    _alert("Host hardware sensor", "WARNING", "hp"),
    _alert("Datastore latency high", "WARNING", "dsn"),
    _alert("Guest file system is full", "WARNING", "vh"),
    _alert("가상 머신 CPU 사용률 높음", "WARNING", "kv"),
    _alert("SQL Server deadlock rate high", "IMMEDIATE", "sp"),
]


class LabClient:
    """객체 열하나(공백·괄호·슬래시·종류 낱말·한글이 든 이름 포함)와 알림 열둘. name 으로 물은 조회를 센다.
    Eleven objects (names with spaces, brackets, a slash, kind words, Hangul) and twelve alerts; lookups by name are counted."""

    def __init__(self):
        self.name_lookups = []

    async def send(self, prepared):
        if prepared.method == "POST":
            return 200, {"alerts": ALERTS}, {}
        asked = (prepared.query or {}).get("name")
        if asked:
            self.name_lookups.append(asked if isinstance(asked, str) else list(asked)[0])
        return 200, {"resourceList": RESOURCES}, {}


def _ask(request, client=None, **kw):
    index = ApiIndex()
    index.add_spec(T.TARGET_SPEC, "product")
    svc = ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                      index, client or LabClient())
    return asyncio.run(svc.query(request=request, **kw))


def _first(out):
    return out["reply"].splitlines()[0]


class TestTheNameArgumentIsTriedWhole(unittest.TestCase):
    """R447-1"""

    def test_a_name_with_brackets_is_that_object_not_the_word_inside(self):
        # 문장에 이름이 없어도, 문장에도 이름이 있어도 같다 / the same with and without the name in the sentence
        for request in ("알림 보여줘", "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘"):
            with self.subTest(request=request):
                out = _ask(request, name="vSAN Cluster(ks-mgmt-cl01)")
                first = _first(out)
                self.assertIn("대상(object) 'vSAN Cluster(ks-mgmt-cl01)' 알람 2건", first)
                self.assertIn("CRITICAL 1", first)
                # 이름 안의 vsan·cluster 는 알림 이름 조건도, 종류도 아니다 / words of the name: no filter, no kind
                self.assertNotIn("포함된", first)
                self.assertNotIn("객체 0개", first)

    def test_a_name_with_a_slash_is_that_object(self):
        for request in ("알림 보여줘", "VDS-ESX09/10 알림 보여줘"):
            with self.subTest(request=request):
                out = _ask(request, name="VDS-ESX09/10")
                self.assertIn("대상(object) 'VDS-ESX09/10' 알람 1건", _first(out))
                self.assertNotIn("객체 0개", _first(out))
                self.assertIn("Uplink redundancy lost", out["reply"])

    def test_the_cluster_itself_is_still_the_cluster(self):
        # 같은 낱말이 든 두 객체: 인자가 클러스터 이름이면 vSAN 객체의 알림을 세지 않는다 / two objects share the word
        # 0건은 그대로다. 같은 줄에 vSAN 객체의 알림이 따로 있다는 말이 붙을 뿐이다(2026-11-14 관리자 결정, test_alert_vsan_note).
        # Still zero; the same line now adds that the vSAN object has alerts of its own (admin decision, 2026-11-14).
        out = _ask("알림 보여줘", name="ks-mgmt-cl01")
        self.assertIn("대상(object) 'ks-mgmt-cl01' 알람은 0건이나", _first(out))
        self.assertIn("| 진행 중(ACTIVE) 대상(object) 'ks-mgmt-cl01' 알람(alerts) | 0 |", out["reply"])

    def test_an_argument_that_is_no_object_as_a_whole_is_read_as_its_words(self):
        # name="esx08 esx09": 그런 이름의 객체가 없으므로 전처럼 두 이름 / no such single object -> two names as before
        out = _ask("알림 현황", name="esx08 esx09")
        self.assertIn("대상(object) 'esx08·esx09' 알람 3건", _first(out))

    def test_a_plain_name_costs_no_extra_lookup(self):
        client = LabClient()
        _ask("esx08 알림 있어?", client, name="esx08")
        self.assertEqual(client.name_lookups, ["esx08"])

    def test_the_sentences_other_name_is_still_added(self):
        # 관리자 QA #447 F2 는 그대로 / F2 still holds: the argument plus the sentence's other name
        out = _ask("esx08과 esx09 알림 현황", name="esx08")
        self.assertIn("대상(object) 'esx08·esx09' 알람 3건", _first(out))


class TestANameHoldingAKindWordIsAName(unittest.TestCase):
    """R447-2"""

    def test_the_named_object_not_every_object_of_that_kind(self):
        for name, alert in (("prod-host-a", "Host hardware sensor"), ("nfs-datastore", "Datastore latency high")):
            for request in ("알림 있어?", f"{name} 알림 있어?"):
                with self.subTest(name=name, request=request):
                    out = _ask(request, name=name)
                    self.assertIn(f"대상(object) '{name}' 알람 1건", _first(out))
                    self.assertIn(alert, out["reply"])

    def test_a_kind_word_inside_a_name_of_another_kind_is_not_the_kind(self):
        # VM "web-host-proxy": 이름 속 host 가 종류로 읽히면 "이름에 … 포함된 호스트 객체 0건" 이 된다
        out = _ask("web-host-proxy 알림 있어?", name="web-host-proxy")
        self.assertIn("대상(object) 'web-host-proxy' 알람 1건", _first(out))
        self.assertIn("Guest file system is full", out["reply"])

    def test_a_missing_name_holding_a_kind_word_says_no_such_object(self):
        out = _ask("알림 있어?", name="db-cluster")
        self.assertIn("'db-cluster' 이름의 객체 0개", _first(out))

    def test_an_argument_that_is_only_kind_words_is_still_the_kind(self):
        for name, head in (("데이터스토어", "데이터스토어(Datastore) 객체의 알람 2건"),
                           ("hosts", "호스트(HostSystem) 객체의 알람 4건"),
                           ("ESXi 호스트", "호스트(HostSystem) 객체의 알람 4건"),
                           ("모든 VM", "VM(VirtualMachine) 객체의 알람 3건")):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertTrue(first.startswith(head), first)
                self.assertNotIn("객체 0개", first)

    def test_a_kind_word_beside_the_name_still_names_other_objects(self):
        # 관리자 2차 QA #447 1번은 그대로 / still: the kind word outside the name keeps the kind
        out = _ask("esx08 호스트의 데이터스토어 알림", name="esx08")
        self.assertIn("이름에 'esx08' 포함된 데이터스토어(Datastore) 객체의 알람 1건", _first(out))


class TestACommonEnglishWordIsNoAlertNameFilter(unittest.TestCase):
    """R447-3"""

    def test_english_sentences_answer_all_of_the_targets_alerts(self):
        for request in ("are there any alerts on esx08?", "what alerts are active on esx08?", "esx08 has any alerts?",
                        "can you show me the alerts that esx08 has?", "esx08 RED 알림 있어?", "esx08 high 알림"):
            for kw in ({}, {"name": "esx08"}):
                with self.subTest(request=request, **kw):
                    first = _first(_ask(request, **kw))
                    self.assertIn("대상(object) 'esx08' 알람 2건", first)
                    self.assertIn("CRITICAL 1, WARNING 1", first)
                    self.assertNotIn("포함된", first)

    def test_a_part_of_a_word_filters_only_through_the_targets_own_alerts(self):
        # "redund" 는 esx08 자신의 알림(redundant uplinks)의 일부다 -> 그 부분 문자열이 조건(616-R2-4: "없어" 라고 적고 바로
        # 아래 표에 그 알림을 냈다). R447-3 의 사고는 다른 객체의 알림에서 부분 문자열을 찾은 것이다 -- esx09 에는 걸리지 않는다.
        # "redund" is part of esx08's own alert: that substring filters (616-R2-4: the line said "absent" above a table
        # row holding it). R447-3 was a substring found in other objects' alerts: for esx09 it does not match.
        first = _first(_ask("esx08 redund 알림 있어?"))
        self.assertIn("대상(object) 'esx08' 알람 이름에 'redund' 포함된 알람 1건", first)
        self.assertNotIn("조건으로 쓰지 않음", first)
        first = _first(_ask("esx09 redund 알림 있어?"))
        self.assertIn("대상(object) 'esx09' 알람 1건", first)
        self.assertNotIn("포함된", first)
        self.assertTrue(first.startswith("'redund' 은(는) 지금 읽은 'esx09' 진행 중 알림 이름에 없어 조건으로 쓰지 않음"), first)

    def test_a_word_only_another_objects_alert_holds_is_answered_as_zero_with_the_targets_total(self):
        # license 는 esx09 의 알림에만 있다. 실제 알림 주제이므로 조건이다: esx08 에는 license 알림이 없다 -- 조건을 버리고
        # "대상 'esx08' 알람 2건" 이라 하면 license 알림 2건으로 읽힌다(QA 616-1). 대상이 조용한 것은 아니므로 그 수도 적는다.
        # "license" is only in esx09's alert. It is a real alert topic, so it filters: esx08 has no license alert.
        # Dropping it answered "2 alerts on esx08", read as two license alerts (QA 616-1). The target's total goes beside.
        for kw in ({}, {"name": "esx08"}):
            with self.subTest(**kw):
                first = _first(_ask("esx08 license 알림 있어?", **kw))
                self.assertIn("대상(object) 'esx08' 알람 이름에 'license' 포함된 알람 0건입니다", first)
                self.assertIn("('esx08' 의 진행 중 알림은 모두 2건, 2 active on the target in all)", first)
                self.assertNotIn("조건으로 쓰지 않음", first)

    def test_a_word_the_targets_alert_holds_still_filters(self):
        for request, topic, kept, gone in (("esx08 NTP 알림 있어?", "ntp", "NTP Servers", "uplinks"),
                                           ("esx08 uplink 알림 있어?", "uplink", "redundant uplinks", "NTP Servers"),
                                           ("any NTP alerts on esx08?", "ntp", "NTP Servers", "uplinks")):
            for kw in ({}, {"name": "esx08"}):
                with self.subTest(request=request, **kw):
                    out = _ask(request, **kw)
                    self.assertIn(f"대상(object) 'esx08' 알람 이름에 '{topic}' 포함된 알람 1건", _first(out))
                    self.assertIn(kept, out["reply"])
                    self.assertNotIn(gone, out["reply"])


class TestAWordTheTargetLacksIsNotDroppedSilently(unittest.TestCase):
    """616-1"""

    def test_each_word_is_judged_on_its_own(self):
        # ntp 는 esx08 의 알림에, license 는 esx09 의 알림에만 있다: 하나라도 대상 밖의 주제면 0건이고 둘 다 적는다 --
        # 맞는 낱말만 적용하고 나머지를 버려 "esx10 cpu memory 알림" 이 'memory' 1건으로 나갔다.
        # ntp is in esx08's alerts, license only in esx09's: one topic outside the target makes it zero and both are
        # named. Applying only the fitting word answered "esx10 cpu memory 알림" with 1 'memory' alert.
        first = _first(_ask("esx08 ntp license 알림"))
        self.assertIn("알람 이름에 'ntp+license' 포함된 알람 0건입니다", first)
        self.assertIn("'esx08' 의 진행 중 알림은 모두 2건", first)

    def test_a_word_no_alert_holds_is_said_and_the_rest_still_filters(self):
        first = _first(_ask("esx08 ntp foobar 알림"))
        self.assertTrue(first.startswith("'foobar' 은(는) 지금 읽은 'esx08' 진행 중 알림 이름에 없어 조건으로 쓰지 않음"
                                         "(not in the alert names read, not applied) -- "), first)
        self.assertIn("대상(object) 'esx08' 알람 이름에 'ntp' 포함된 알람 1건", first)

    def test_a_topic_word_that_already_filters_is_not_also_called_unused(self):
        # gpu 는 _ALERT_TOPICS 의 조건이다 -- "조건으로 쓰지 않음" 과 "'gpu' 포함된 0건" 이 한 줄에 나가면 안 된다
        first = _first(_ask("esx08 GPU 알림"))
        self.assertIn("대상(object) 'esx08' 알람 이름에 'gpu' 포함된 알람 0건입니다", first)
        self.assertNotIn("조건으로 쓰지 않음", first)

    def test_the_sentences_plural_matches_the_alerts_singular(self):
        # "licenses" 를 두고 알림 이름에 없다고 적으면 License 알림 옆에서 틀린 말이다 / "absent" would be wrong beside "License …"
        first = _first(_ask("esx09 licenses 알림"))
        self.assertIn("대상(object) 'esx09' 알람 이름에 'license' 포함된 알람 1건", first)

    def test_sentence_filler_is_neither_a_filter_nor_named(self):
        # R447-3 의 답은 그대로이고 군말은 첫 줄에 실리지 않는다 / R447-3 holds, and filler is not put on the first line
        for request in ("are there any alerts on esx08?", "how many alerts does esx08 have?",
                        "are there critical alerts on esx08 right now?", "what is wrong with esx08 alerts"):
            with self.subTest(request=request):
                first = _first(_ask(request))
                self.assertTrue(first.startswith("대상(object) 'esx08' 알람 2건"), first)


class TestAKindWordWithFillerIsStillTheKind(unittest.TestCase):
    """616-2"""

    def test_kind_words_with_filler_are_the_kind_and_cost_no_object_lookup(self):
        host, cluster = "호스트(HostSystem) 객체의 알람 4건", "클러스터(ClusterComputeResource) 객체의 알람 2건"
        for name, head in (("호스트 알림", host), ("host alerts", host), ("호스트 목록", host), ("all the hosts", host),
                           ("호스트(host)", host), ("HostSystem", host), ("각 호스트", host), ("호스트별", host),
                           ("호스트, 클러스터", host), ("the cluster", cluster), ("클러스터별", cluster)):
            with self.subTest(name=name):
                client = LabClient()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertTrue(first.startswith(head), first)
                self.assertEqual(client.name_lookups, [])

    def test_a_name_beside_a_kind_word_is_looked_up_as_the_name(self):
        for name, target in (("prod-host-a 호스트", "prod-host-a"), ("호스트 prod-host-a", "prod-host-a"),
                             ("SQL Prod 01 VM", "SQL Prod 01"), ("esx08 호스트", "esx08")):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertIn(f"대상(object) '{target}' 알람", first)
                self.assertNotIn("객체 0개", first)

    def test_a_kind_word_inside_a_bracketed_name_is_part_of_the_name(self):
        self.assertIn("대상(object) 'vSAN Cluster(ks-mgmt-cl01)' 알람 2건",
                      _first(_ask("알림 있어?", name="vSAN Cluster(ks-mgmt-cl01)")))


class TestANamedChipIsOfferedOnlyWhenTheSentencePathReadsTheSameName(unittest.TestCase):
    """616-3"""

    def test_a_name_the_sentence_path_cannot_read_gets_no_named_chip(self):
        for name in ("vSAN Cluster(ks-mgmt-cl01)", "prod-host-a", "VDS-ESX09/10", "운영DB01", "SQL Prod 01"):
            with self.subTest(name=name):
                out = _ask("알림 보여줘", name=name)
                self.assertIn(f"대상(object) '{name}' 알람", _first(out))
                self.assertTrue(out.get("next"))
                for chip in out["next"]:
                    self.assertNotIn(name, chip)
                    # 이름 칩 자리를 대상을 모르는 칩으로 채우지 않는다 / no padding with a chip that knows no target
                    self.assertNotIn("용량", chip)

    def test_every_named_chip_pressed_without_name_answers_the_same_target(self):
        for request, kw, target in (("esx08 알림 있어?", {}, "esx08"), ("알림 보여줘", {"name": "esx08"}, "esx08"),
                                    ("esx08과 esx09 알림 현황", {}, "esx08·esx09"),
                                    ("알림 보여줘", {"name": "ks-mgmt-cl01"}, "ks-mgmt-cl01")):
            with self.subTest(request=request, **kw):
                # vSAN 객체 칩("vSAN Cluster(ks-mgmt-cl01) 알림 보여줘")은 다른 객체를 묻는 칩이다 -- test_alert_vsan_note 가 본다.
                # The vSAN object's chip asks about another object on purpose; test_alert_vsan_note covers it.
                # VMkernel MTU 확인 칩(#384)은 알림이 아니라 vCenter 의 표를 묻는다 -- test_alert_check_chip_384 가 본다.
                # The VMkernel MTU check chip (#384) asks vCenter's table, not the alerts; test_alert_check_chip_384 covers it.
                named = [c for c in _ask(request, **kw)["next"] if all(n in c for n in target.split("·"))
                         and not c.startswith("vSAN Cluster(") and not c.endswith("VMkernel MTU 보여줘")]
                self.assertTrue(named)
                for chip in named:
                    self.assertIn(f"대상(object) '{target}' 알람", _first(_ask(chip)), chip)


class TestANameIsLookedUpOnce(unittest.TestCase):
    """616-4"""

    def test_a_name_confirmed_whole_is_not_looked_up_again(self):
        for name in ("vSAN Cluster(ks-mgmt-cl01)", "VDS-ESX09/10", "SQL Prod 01"):
            with self.subTest(name=name):
                client = LabClient()
                _ask("알림 보여줘", client, name=name)
                self.assertEqual(client.name_lookups, [name])

    def test_an_argument_listing_names_is_not_looked_up_whole(self):
        for name, asked in (("esx08, esx09", ["esx08", "esx09"]), ("esx08;esx09", ["esx08", "esx09"]),
                            ("esx08 and esx09", ["esx08", "esx09"]), ("esx08과 esx09", ["esx08", "esx09"])):
            with self.subTest(name=name):
                client = LabClient()
                out = _ask("알림 현황", client, name=name)
                self.assertEqual(client.name_lookups, asked)
                self.assertIn("대상(object) 'esx08·esx09' 알람 3건", _first(out))

    def test_a_plain_name_beside_a_kind_word_costs_one_lookup(self):
        client = LabClient()
        _ask("알림 있어?", client, name="esx08 호스트")
        self.assertEqual(client.name_lookups, ["esx08"])

    def test_an_argument_that_is_no_object_is_still_looked_up_once_as_itself(self):
        client = LabClient()
        out = _ask("알림 보여줘", client, name="vSAN Cluster")
        self.assertEqual(client.name_lookups.count("vSAN Cluster"), 1)
        self.assertIn("'vSAN Cluster' 이름의 객체 0개", _first(out))


import time  # noqa: E402


def _at(name, level, rid, status="ACTIVE", hours_ago=48.0):
    return {"alertDefinitionName": name, "alertLevel": level, "status": status, "resourceId": rid,
            "startTimeUTC": int(time.time() * 1000) - int(hours_ago * 3600000)}


SCOPED_RESOURCES = RESOURCES + [_res("h10", "esx10.rainbow.lab", "HostSystem"), _res("e1", "edge01", "VirtualMachine")]
SCOPED_ALERTS = [
    _at("NTP Servers are not reachable", "WARNING", "h8"),
    _at("Host has lost redundant uplinks", "CRITICAL", "h8"),
    _at("Host BMC sensor count exceeds threshold", "WARNING", "h8"),
    _at("License is about to expire", "WARNING", "h9"),
    _at("DNS resolution failed", "CRITICAL", "h9", "CANCELED", 5),
    _at("Host high memory usage", "WARNING", "h10"),
    _at("Host has lost connection to vCenter", "CRITICAL", "h10"),
    _at("ESXi host NTP time is out of sync", "WARNING", "h10"),
    _at("Certificates are about to expire", "WARNING", "h10"),
    _at("Datastore is running out of disk space", "CRITICAL", "d8"),
    _at("vSAN cluster partition detected", "CRITICAL", "c1"),
    _at("IP address conflict detected", "CRITICAL", "e1"),
    _at("Guest process is not running", "WARNING", "e1"),
    _at("Virtual machine has snapshots older than 7 days", "WARNING", "e1"),
]


class ScopedClient(LabClient):
    """질문의 범위(진행 중·심각도·기간)를 지키는 Operations -- 범위 밖의 알림은 돌려주지 않는다. 범위를 무시하는 대역으로는
    "읽은 범위만 말한다" 를 시험할 수 없다. / An Operations that honours the body's scope (active, severity, period):
    with a fake that ignores it, "speak only of what was read" cannot be tested."""

    def __init__(self, alerts=None):
        super().__init__()
        self.alerts = SCOPED_ALERTS if alerts is None else alerts

    async def send(self, prepared):
        if prepared.method == "POST":
            body = prepared.body or {}
            out = self.alerts
            if body.get("activeOnly"):
                out = [a for a in out if a["status"] == "ACTIVE"]
            if body.get("alertCriticality"):
                out = [a for a in out if a["alertLevel"] in body["alertCriticality"]]
            rng = body.get("startTimeRange")
            if rng:
                out = [a for a in out if rng["startTime"] <= a["startTimeUTC"] <= rng["endTime"]]
            return 200, {"alerts": out}, {}
        asked = (prepared.query or {}).get("name")
        if asked:
            asked = asked if isinstance(asked, str) else list(asked)[0]
            self.name_lookups.append(asked)
            return 200, {"resourceList": [r for r in SCOPED_RESOURCES
                                          if asked.lower() in r["resourceKey"]["name"].lower()]}, {}
        return 200, {"resourceList": SCOPED_RESOURCES}, {}


def _scoped(request, alerts=None, **kw):
    return _ask(request, ScopedClient(alerts), **kw)


class TestAWordIsJudgedOnTheTargetsAlertNamesAsRead(unittest.TestCase):
    """3회차 규칙 1~5 / round 3, rules 1-5"""

    # --- 규칙 1: R447-3 의 기능어·색·단계 말은 대상의 알림에 있어도 조건이 아니다 / rule 1: never a filter
    def test_a_function_or_level_word_is_no_filter_even_when_the_targets_alert_holds_it(self):
        for request in ("esx10 high 알림", "esx10 has 알림", "are there any alerts on esx10?",
                        "esx10 critical high 알림", "지난 7일 esx10 high 알림"):
            with self.subTest(request=request):
                first = _first(_scoped(request))
                self.assertIn("대상(object) 'esx10' 알람", first)
                self.assertNotIn("포함된", first)
                self.assertNotIn("조건으로 쓰지 않음", first)

    # --- 규칙 2: 대상의 알림 이름에 낱말 단위로 있으면 조건 / rule 2: a whole word of the target's alert names filters
    def test_a_plural_in_es_matches_the_singular(self):
        # 616-R2-4: "'addresses' 이(가) 든 알림 이름은 없어" 라고 적고 "IP address conflict detected" 를 전체 표에 냈다
        for request, word, kept in (("edge01 addresses 알림", "address", "IP address conflict"),
                                    ("edge01 processes 알림", "process", "Guest process"),
                                    ("edge01 snapshot 알림", "snapshot", "has snapshots"),
                                    ("edge01 critical addresses 알림", "address", "IP address conflict"),
                                    ("지난 7일 edge01 addresses 알림", "address", "IP address conflict")):
            with self.subTest(request=request):
                out = _scoped(request)
                self.assertIn(f"대상(object) 'edge01' 알람 이름에 '{word}' 포함된", _first(out))
                self.assertIn("알람 1건", _first(out))
                self.assertIn(kept, out["reply"])
                self.assertNotIn("조건으로 쓰지 않음", _first(out))

    def test_stripping_never_makes_another_word(self):
        forms = ToolService._word_forms
        self.assertEqual(forms("dns"), {"dns"})              # not "dn"
        self.assertEqual(forms("access"), {"access"})        # "ss" stays
        self.assertEqual(forms("has"), {"has"})
        self.assertEqual(forms("status"), {"status", "statu"})
        self.assertEqual(forms("licenses"), {"licenses", "license"})   # -es only after s, x, z, ch, sh
        self.assertEqual(forms("addresses"), {"addresses", "addresse", "address"})
        # dns 는 "DNS …" 에만 맞고, "dn" 이나 다른 낱말에 맞지 않는다 / dns matches only the word dns
        self.assertEqual(ToolService._same_word("dns", ["dn", "dnss", "resolution"], False), "")
        self.assertEqual(ToolService._same_word("dns", ["dns"], False), "dns")

    def test_the_word_as_written_also_matches_its_plural_but_a_plural_is_not_cut_down(self):
        # 616-R3-1: uplink 로 물으면 "Uplink flapping" 과 "Uplinks down" 둘 다(3회차는 앞의 것만 -- CRITICAL 이 빠졌다),
        # uplinks 로 물으면 뒤의 것만 / asked "uplink": both (round 3 kept the first only and lost the CRITICAL one);
        # asked "uplinks": the plural only, the asked word is never cut down
        alerts = [_at("Uplink flapping", "WARNING", "h8"), _at("Uplinks down", "CRITICAL", "h8")]
        out = _scoped("esx08 uplink 알림", alerts)
        self.assertIn("알람 이름에 'uplink' 포함된 알람 2건", _first(out))
        self.assertIn("CRITICAL 1, WARNING 1", _first(out))
        out = _scoped("esx08 uplinks 알림", alerts)
        self.assertIn("알람 이름에 'uplinks' 포함된 알람 1건", _first(out))
        self.assertIn("Uplinks down", out["reply"])
        self.assertNotIn("Uplink flapping", out["reply"])

    def test_an_alert_naming_the_plural_is_not_left_out_of_the_count(self):
        # 616-R3-1 의 재현: "esx08 uplink 알림" 이 "'uplink' 포함된 알람 1건 -- IMMEDIATE 1" (d45f372 는 2건)
        alerts = SCOPED_ALERTS + [_at("Network uplink down", "IMMEDIATE", "h8", hours_ago=2),
                                  _at("Uplink redundancy lost", "WARNING", "h10"),
                                  _at("Certificate is about to expire", "WARNING", "h8", "CANCELED", 72),
                                  _at("Certificates are about to expire", "WARNING", "h8", "CANCELED", 80)]
        both = "대상(object) 'esx08' 알람 이름에 'uplink' 포함된 알람 2건(진행 중 2건, 해소 0건)"
        for request, kw, head, levels in (
                ("esx08 uplink 알림", {}, both, "CRITICAL 1, IMMEDIATE 1"),
                ("esx08 uplink 알림", {"name": "esx08"}, both, "CRITICAL 1, IMMEDIATE 1"),
                ("esx08 esx10 uplink 알림", {}, "대상(object) 'esx08·esx10' 알람 이름에 'uplink' 포함된 알람 3건",
                 "CRITICAL 1, IMMEDIATE 1, WARNING 1"),
                # CRITICAL 만 읽으면 그대로인 낱말은 없고 복수형만 있다 / only the plural is in what was read
                ("esx08 critical uplink 알림", {}, "대상(object) 'esx08' 알람 이름에 'uplink' 포함된 알람 1건", "CRITICAL 1"),
                ("지난 7일 esx08 certificate 알림 있어?", {},
                 "대상(object) 'esx08' 알람 이름에 'certificate' 포함된 알람 2건(진행 중 0건, 해소 2건)", ""),
                ("지난 7일 esx08 certificates 알림 있어?", {},
                 "대상(object) 'esx08' 알람 이름에 'certificates' 포함된 알람 1건(진행 중 0건, 해소 1건)", "")):
            with self.subTest(request=request, kw=kw):
                first = _first(_scoped(request, alerts, **kw))
                self.assertIn(head, first)
                self.assertIn(levels, first)

    def test_a_word_filters_as_a_word_not_as_a_substring_of_other_alerts_of_the_target(self):
        # "out" 은 "out of sync" 의 낱말이다 -- "about to expire" 까지 2건으로 세지 않는다(d45f372 는 2건)
        out = _scoped("esx10 out 알림")
        self.assertIn("대상(object) 'esx10' 알람 이름에 'out' 포함된 알람 1건", _first(out))
        self.assertIn("out of sync", out["reply"])
        self.assertNotIn("about to expire", out["reply"])

    # --- 규칙 3: 낱말로는 없고 대상의 알림 이름에 부분 문자열로 있으면 그 부분 문자열이 조건 / rule 3
    def test_a_prefix_of_a_word_in_the_targets_alert_filters(self):
        for request, target, word, kept in (("ks-mgmt-cl01 part 알림", "ks-mgmt-cl01", "part", "partition detected"),
                                            ("edge01 snap 알림", "edge01", "snap", "has snapshots"),
                                            ("esx10 conn 알림", "esx10", "conn", "lost connection"),
                                            ("edge01 old 알림", "edge01", "old", "older than 7 days"),
                                            ("esx10 critical conn 알림", "esx10", "conn", "lost connection"),
                                            ("지난 7일 ks-mgmt-cl01 part 알림", "ks-mgmt-cl01", "part", "partition detected")):
            with self.subTest(request=request):
                out = _scoped(request)
                self.assertIn(f"대상(object) '{target}' 알람 이름에 '{word}' 포함된", _first(out))
                self.assertIn("알람 1건", _first(out))
                self.assertIn(kept, out["reply"])
                self.assertNotIn("조건으로 쓰지 않음", _first(out))

    # --- 규칙 4: 군말은 대상의 알림에 있으면 조건, 없으면 조용히 / rule 4: filler filters when present, else silent
    def test_filler_the_targets_alert_holds_is_a_filter(self):
        # 616-R2-3: 'count' 1건이 전체로 바뀌었다 / the 1 'count' alert became all of the target's
        for request in ("esx08 count 알림 있어?", "esx08 alert count", "count of alerts on esx08",
                        "지난 7일 esx08 count 알림"):
            with self.subTest(request=request):
                out = _scoped(request)
                self.assertIn("대상(object) 'esx08' 알람 이름에 'count' 포함된 알람 1건", _first(out))
                self.assertIn("sensor count exceeds", out["reply"])

    def test_filler_the_targets_alerts_lack_is_dropped_without_a_word(self):
        # esx09 에는 count 알림이 없다(esx08 에만) -- 군말은 0건으로도, "조건으로 쓰지 않음" 으로도 만들지 않는다
        for request, target, total in (("how many alerts does esx08 have?", "esx08", 3),
                                       ("esx09 count 알림 있어?", "esx09", 1),
                                       ("what is wrong with esx10 alerts right now", "esx10", 4),
                                       ("esx08 critical count 알림", "esx08", 1)):   # count 알림은 WARNING 이다
            with self.subTest(request=request):
                first = _first(_scoped(request))
                self.assertTrue(first.startswith(f"대상(object) '{target}' 알람 {total}건"), first)

    def test_filler_is_a_filter_as_a_whole_word_only_never_as_a_part_of_one(self):
        # 616-R3-3: own 이 "Network uplink down" 에, two 가 network 에, out 이 timeout 에 걸려 1건으로 좁아졌다(1회차는 전체)
        alerts = SCOPED_ALERTS + [_at("Network uplink down", "IMMEDIATE", "h8"), _at("Heartbeat timeout", "CRITICAL", "h8")]
        for request in ("what alerts does esx08 own?", "show me two alerts on esx08", "is esx08 out of alerts?",
                        "esx08 own 알림"):
            with self.subTest(request=request):
                first = _first(_scoped(request, alerts))
                self.assertTrue(first.startswith("대상(object) 'esx08' 알람 5건"), first)
        # 군말이 아닌 낱말의 부분 문자열(규칙 3)은 그대로다 / rule 3 still holds for a word that is no filler
        self.assertIn("알람 이름에 'heart' 포함된 알람 1건", _first(_scoped("esx08 heart 알림", alerts)))

    # --- 규칙 5a: 같은 범위의 다른 객체 알림에 낱말로 있으면 0건 + 범위를 적은 대상의 알림 수 / rule 5a
    def test_zero_says_what_the_targets_count_covers(self):
        # 616-R2-2: 심각도로 좁힌 1건을 "모두 1건" 이라 했다 / a severity-narrowed 1 was called "1 in all"
        first = _first(_scoped("esx08 license 알림 있어?"))
        self.assertIn("'license' 포함된 알람 0건입니다('esx08' 의 진행 중 알림은 모두 3건, 3 active on the target in all)", first)
        first = _first(_scoped("esx10 critical uplinks 알림"))
        self.assertIn("'uplinks' 포함된 CRITICAL 알람 0건입니다(같은 조건의 'esx10' 알림은 1건, "
                      "1 on the target under the same conditions)", first)
        self.assertNotIn("모두", first)
        first = _first(_scoped("지난 7일 esx08 license 알림"))
        self.assertIn("'license' 포함된 알람 0건입니다(같은 조건의 'esx08' 알림은 3건", first)
        self.assertNotIn("모두", first)

    def test_with_a_kind_the_count_is_of_that_kind(self):
        # 이름 + 종류: 대상은 esx08 이 든 데이터스토어(1건)이지 호스트 esx08(3건)이 아니다
        first = _first(_scoped("esx08 호스트의 데이터스토어 license 알림"))
        self.assertIn("이름에 'esx08' 포함된 데이터스토어(Datastore) 객체의 알람 이름에 'license' 포함된 알람 0건입니다"
                      "(이름에 'esx08' 포함된 데이터스토어의 진행 중 알림은 모두 1건", first)

    def test_a_word_outside_the_scope_read_is_not_another_objects_topic(self):
        # dns 는 esx09 의 해소된 알림에만 있다: 진행 중만 읽은 질문에서는 어느 알림에도 없는 낱말이다(0건이 아니라 규칙 5b)
        first = _first(_scoped("esx08 dns 알림"))
        self.assertTrue(first.startswith("'dns' 은(는) 지금 읽은 'esx08' 진행 중 알림 이름에 없어 조건으로 쓰지 않음"), first)
        # 기간으로 읽으면 esx09 의 그 알림이 보인다 -> esx08 에는 0건 / read by period it is seen: zero for esx08
        first = _first(_scoped("지난 7일 esx08 dns 알림"))
        self.assertIn("'dns' 포함된 알람 0건입니다(같은 조건의 'esx08' 알림은 3건", first)

    # --- 규칙 5b: 그 밖에는 조건 없이, 읽은 범위만 말한다 / rule 5b: nothing filtered, only what was read is spoken of
    def test_the_line_speaks_only_of_the_alert_names_read(self):
        # 616-R2-1: esx10 의 WARNING "Host high memory usage" 를 두고 "'memory' 이(가) 든 알림 이름은 없어" 라고 단정했다
        tail = " 알림 이름에 없어 조건으로 쓰지 않음(not in the alert names read, not applied) -- "
        for request, lead, rest in (
                ("esx10 critical memory 알림", "'memory' 은(는) 지금 읽은 'esx10' CRITICAL 진행 중", "대상(object) 'esx10' 알람 1건"),
                ("esx10 심각한 memory 알림", "'memory' 은(는) 지금 읽은 'esx10' CRITICAL/IMMEDIATE 진행 중",
                 "대상(object) 'esx10' 알람 1건"),
                ("esx09 지난 1시간 dns 알림", "'dns' 은(는) 지금 읽은 'esx09' 기간 내", ""),
                ("esx08 foobar 알림", "'foobar' 은(는) 지금 읽은 'esx08' 진행 중", "대상(object) 'esx08' 알람 3건"),
                ("esx08 ntp foobar 알림", "'foobar' 은(는) 지금 읽은 'esx08' 진행 중",
                 "대상(object) 'esx08' 알람 이름에 'ntp' 포함된 알람 1건")):
            with self.subTest(request=request):
                first = _first(_scoped(request))
                self.assertTrue(first.startswith(lead + tail + rest), first)
                # 전체 단정은 쓰지 않는다 / no claim about every alert
                self.assertNotIn("알림 이름은 없어", first)
                self.assertNotIn("어느 알림에도", first)

    def test_the_same_word_filters_once_the_scope_holds_it(self):
        # 같은 낱말이 범위가 넓어지면 조건이다: 진행 중 전체에서는 esx10 의 memory 알림 1건
        out = _scoped("esx10 memory 알림")
        self.assertIn("대상(object) 'esx10' 알람 이름에 'memory' 포함된 알람 1건", _first(out))


class TestAKindWordWithUnlistedFillerIsTheKind(unittest.TestCase):
    """616-R2-5"""

    HOST, CLUSTER = "호스트(HostSystem) 객체의 알람 4건", "클러스터(ClusterComputeResource) 객체의 알람 2건"

    def test_a_kind_word_with_a_particle_or_any_filler_is_the_kind_once_no_object_has_that_name(self):
        # 종류 낱말(+조사·문장부호)뿐인 인자: 이름을 찾은 적이 없으므로 종류 답 그대로 / kind words only: the kind answer as is
        for name, head in (("호스트의", self.HOST), ("호스트에", self.HOST), ("호스트에서", self.HOST), ("Hosts:", self.HOST),
                           ("hosts.", self.HOST), ("호스트와 클러스터", self.HOST),
                           ("클러스터의", self.CLUSTER), ("모든 클러스터의", self.CLUSTER)):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertTrue(first.startswith(head), first)
                self.assertNotIn("객체 0개", first)
        # 군말이 붙은 인자: 통째로 찾아 보고 없어서 종류로 답한 것이므로 첫 줄이 그렇다고 밝힌다(#617 B) -- 답은 여전히 종류다
        # With filler: looked up whole, no such object, so the kind answers and the first line says so (#617 B).
        for name in ("each host", "호스트 상태", "호스트 이슈", "호스트 전부", "호스트 알림 현황", "active host alerts",
                     "critical host alerts", "진행 중 호스트 알림", "host system", "esx hosts", "물리 호스트",
                     "hosts in cluster", "클러스터 내 호스트", "hosts and clusters", "호스트 및 VM"):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                said = (f"'{name}' 이름의 객체는 없어 호스트(HostSystem) 전체로 답함"
                        "(no object by that name; answered for the kind) -- ")
                self.assertTrue(first.startswith(said + self.HOST), first)
                self.assertNotIn("객체 0개", first)

    def test_the_severity_and_period_of_the_sentence_still_apply(self):
        first = _first(_scoped("critical 알림 있어?", name="호스트의"))
        self.assertTrue(first.startswith("호스트(HostSystem) 객체의 알람 2건"), first)
        self.assertIn("CRITICAL 2", first)
        first = _first(_scoped("지난 7일 알림 요약", name="each host"))
        self.assertIn("호스트(HostSystem) 객체의 알람 9건(진행 중 8건, 해소 1건)", first)

    def test_a_kind_word_joined_into_a_name_is_a_name(self):
        # 하이픈·숫자로 붙은 종류 낱말은 이름꼴이다: 없는 이름은 "객체 0개"(R447-2), 종류 전체로 바꾸지 않는다
        for name in ("db-cluster", "host01", "cluster1", "esx99 호스트", "호스트 esx99", "db-cluster 클러스터",
                     "web_proxy 호스트의"):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertIn("이름의 객체 0개", first)
                self.assertFalse(first.startswith(("호스트(", "클러스터(")), first)

    def test_an_object_with_that_name_is_still_the_object(self):
        for name in ("prod-host-a", "nfs-datastore", "web-host-proxy", "prod-host-a 호스트의", "vSAN Cluster(ks-mgmt-cl01)"):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertIn("대상(object) '", first)
                self.assertNotIn("객체의 알람", first)

    def test_a_kind_word_with_only_a_particle_or_punctuation_costs_no_object_lookup(self):
        for name in ("호스트의", "호스트에서", "Hosts:", "hosts.", "클러스터의", "모든 클러스터의", "호스트와 클러스터"):
            with self.subTest(name=name):
                client = LabClient()
                _ask("알림 있어?", client, name=name)
                self.assertEqual(client.name_lookups, [])

    def test_a_real_object_named_with_a_kind_word_is_that_object(self):
        # 616-R4-1: 조회 없이 종류로 읽으면 "Management Cluster" 라는 객체가 클러스터 전체로 답한다 -- 통째 조회가 먼저다
        # #617 A: 통째 조회 한 번뿐이다 -- 군말뿐인 나머지("상태", "each", "in")는 더 조회하지 않는다
        # #617 A: the whole-name lookup and no other; a remainder of filler only is not looked up.
        for name in ("호스트 상태", "each host", "hosts in cluster"):
            with self.subTest(name=name):
                client = LabClient()
                _ask("알림 있어?", client, name=name)
                self.assertEqual(client.name_lookups, [name])
        # QA 618-1: 군말이 아닌 나머지는 이름일 수 있어 한 번 더 조회한다 -- 이 가짜에는 "Management Cluster" 가 없다
        # QA 618-1: a remainder that is no filler may be a name and gets one more lookup; this fake has no such object.
        client = LabClient()
        _ask("알림 있어?", client, name="Management Cluster")
        self.assertEqual(client.name_lookups, ["Management Cluster", "Management"])

    def test_a_name_like_piece_beside_the_kind_word_is_still_looked_up(self):
        # 이름꼴 조각이 옆에 있으면 종류로 먼저 읽지 않는다 -- 없는 이름은 "객체 0개", 있는 이름은 그 객체(R447-2)
        for name, asked in (("esx99 호스트", "esx99"), ("db-cluster 클러스터", "db-cluster"), ("호스트 esx99", "esx99")):
            with self.subTest(name=name):
                client = LabClient()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertIn(asked, client.name_lookups)
                self.assertIn("이름의 객체 0개", first)
        client = LabClient()
        first = _first(_ask("알림 있어?", client, name="prod-host-a 호스트"))
        self.assertIn("대상(object) 'prod-host-a' 알람 1건", first)

    def test_another_name_in_the_sentence_keeps_the_argument_a_name(self):
        # 문장에 다른 이름이 있으면 인자를 종류로 읽지 않는다 -- "호스트 상태" 라는 객체가 없다는 말이 빠지지 않게
        first = _first(_ask("esx08 알림 있어?", name="호스트 상태"))
        self.assertIn("'호스트 상태' 이름의 객체 0개", first)
        self.assertIn("'esx08'", first)

    def test_a_product_word_keeps_the_kind_off(self):
        # NSX·vSAN 객체는 다른 종류에 알림이 걸린다(_ALERT_KIND_OFF) -- 종류로 거르지 않는다
        self.assertIn("'vSAN Cluster' 이름의 객체 0개", _first(_ask("알림 보여줘", name="vSAN Cluster")))


class TestSeveralNamesBesideAKindWordCostNoWastedLookup(unittest.TestCase):
    """616-R2-7"""

    def test_names_beside_kind_words_are_looked_up_once_each(self):
        for name, asked, target in (("esx08 esx09 호스트", ["esx08", "esx09"], "esx08·esx09"),
                                    ("esx08 esx09 hosts", ["esx08", "esx09"], "esx08·esx09"),
                                    ("esx08 호스트의 데이터스토어", ["esx08"], "esx08")):
            with self.subTest(name=name):
                client = LabClient()
                out = _ask("알림 있어?", client, name=name)
                self.assertEqual(client.name_lookups, asked)
                self.assertIn(f"대상(object) '{target}' 알람", _first(out))


if __name__ == "__main__":
    unittest.main()
