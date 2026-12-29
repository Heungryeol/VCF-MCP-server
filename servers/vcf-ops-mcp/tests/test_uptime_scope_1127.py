"""#1127 후속(#956 O-59): 업타임 표의 범위·대상·제외 좁히기와 이름 속 업타임 낱말 판정을 끈 것(#1131 관리자 결정 4·12·13회차).

"ks-mgmt-cl01 호스트 업타임" 의 범위 좁히기(#1127)와 이름 지목 좁히기는 #1131 QA 11회 동안 회차마다 새 P2 를 내어 결정 4(12-20)로 껐고,
남겨 둔 제외 적용은 12회차 R12-1(부정·다른 절의 제외 낱말에도 행을 지움 -- "esx08 제외하지 말고 호스트 업타임" 에서 esx08 이 빠짐)로,
마지막 남은 이름 속 업타임 낱말 판정(uptime.said)은 13회차 R13-1("vm-uptime 보여줘"·"VM_uptime 조회" 의 붙은 낱말을 이름으로 지워 main 의
업타임 표를 목록·no_match 로 바꿈)로 껐다. 업타임 표는 예외 없이 main(951a792)의 표 그대로다. "app-uptime VM 조회" 가 모든 VM 의 업타임
표인 것은 main 에서도 그런 기존 결함이고, 인벤토리에 있는 이름일 때만 지우는 재설계는 범위·제외 재설계와 함께 후속 행이다. 순위·capacity
경로의 제외 거절·"적용하지 않음" 줄은 남는다.
The uptime table's scope, target and exclusion narrowing (#1131 admin decision 4, QA r12 R12-1) and its name-word
guard (uptime.said, QA r13 R13-1) are off: its answers are main's again, with no exception. The ranking and capacity
routes keep their exclusion refusals and "not applied" line.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uptime_scope_1127
"""
import asyncio
import json
import unittest
from unittest import mock

import test_scope_trend as T
from product_mcp import capacity, paging, scope, uptime
from product_mcp.tools import ToolService

UP = {"key": "sys|uptime_latest", "name": "System|Uptime", "unit": "Second(s)"}


class UptimeLab(T.Lab):
    """Two clusters (ks-mgmt-cl01 = esx08·esx09, ks-prod-cl02 = esx10) with an uptime in the host and VM catalogs."""
    SECONDS = {"h1": 77 * 86400.0, "h2": 82 * 86400.0, "h3": 40 * 86400.0,
               "v1": 5 * 86400.0, "v2": 9 * 86400.0, "v3": 2 * 86400.0, "v4": 100.0, "v5": 7.0, "v7": 3 * 86400.0, "v8": 60.0}

    async def send(self, prepared):
        url = str(prepared.url)
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        if "/resourcekinds/" in url and url.split("?")[0].endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [{"key": "cpu|usage_average", "name": "CPU|Usage", "unit": "%"},
                                                    dict(UP)]}, {}
        if "/resourcekinds/" in url:
            return 200, {"resourceTypeAttributes": []}, {}
        if "stats/latest/query" in url and body.get("statKey") == [UP["key"]]:
            self.calls.append(url)
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": UP["key"]},
                                                                              "data": [self.SECONDS[r]]}]}}
                                    for r in body["resourceId"] if r in self.SECONDS]}, {}
        return await super().send(prepared)


def ask(q, lab=None):
    paging.clear()
    return asyncio.run(T.service(lab or UptimeLab()).query(q, name=""))


def names(out):
    return [ln.split(" | ")[0].lstrip("| ") for ln in out.get("reply", "").splitlines()
            if ln.startswith("| ") and not ln.startswith("| 이름")]


ALL_HOSTS = ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"]
ALL_VMS = ["brcm-mcp-photon5-build", "bvx-mcp", "ks-ops", "ks-vsp-d229f", "no-data", "old-off", "prod-db"]


def _esx10_vm_lab():
    """A nested-ESXi VM named "esx10" beside the host esx10.rainbow.lab."""
    lab = UptimeLab()
    lab.kinds["VirtualMachine"] = lab.kinds["VirtualMachine"] + [T.res("v8", "esx10", "VirtualMachine")]
    return lab


def _broken_relationships_lab():
    class Broken(UptimeLab):
        async def send(self, prepared):
            if "/relationships/" in str(prepared.url):
                return 500, {"message": "boom"}, {}
            return await super().send(prepared)
    return Broken()


def _datastore_lab():
    lab = UptimeLab()
    lab.kinds["Datastore"] = [T.res("d9", "nfs-ds01.rainbow.lab", "Datastore")]
    return lab


def _failed_vm_list_lab():
    lab = UptimeLab()
    lab.fail_kinds = {"VirtualMachine"}
    return lab


# The used keys of the scope, target and exclusion narrowing #1131 rounds 1-12 built (admin decision 4 and the r12
# decision took them out). None of them may come back without the redesign.
# 결정 4·12회차 결정으로 걷은 범위·대상·제외 좁히기의 used 키 -- 재설계 없이 돌아오지 않는다.
NARROWING_KEYS = ("uptime_scope", "uptime_scope_count", "uptime_not_narrowed", "uptime_not_narrowed_count",
                  "uptime_unread_words", "uptime_unread_words_count", "uptime_not_found", "uptime_not_found_count",
                  "uptime_unmatched", "uptime_excluded", "uptime_excluded_count", "uptime_exclusion_unread",
                  "uptime_exclusion_unread_count")

# Sentences the scope or target narrowing of #1131 rounds 1-11 answered with fewer rows than main (a cluster, a host's
# VMs, a name that is the asked kind itself, a name list) or with a "not narrowed" line: each is main's (951a792)
# whole table again, with nothing on the first line and no relationship read. (sentence, rows, lab factory)
# 결정 4: 범위·대상 좁히기로 main 보다 적은 행이나 "좁히지 않음" 줄을 내던 문장 -- 모두 main 의 전체 표, 첫 줄에 아무 말 없음, 관계 조회 없음.
MAINS = [(q, ALL_HOSTS, UptimeLab) for q in (
    # the cluster or host said is a scope (r1 #1127)
    "ks-mgmt-cl01 호스트 업타임", "ks-mgmt-cl01 의 호스트 업타임 알려줘", "ks-mgmt-cl01 에서 호스트 가동 시간", "ks-prod-cl02 호스트 업타임",
    "ks-mgmt-cl01 안 호스트 업타임", "ks-dev-cl99 호스트 업타임",
    # Codex P2 (e21b33c tools.py L1403): esx10 was dropped without a word -- main's table holds it
    "ks-mgmt-cl01 및 esx10 호스트 업타임",
    # a name that is the asked kind itself, alone or listed (r1-r5)
    "esx08 호스트 업타임", "esx08 호스트의 업타임", "esx08 의 업타임 호스트로 알려줘", "esx08, esx09 호스트 업타임",
    "esx08 과 esx09 호스트 업타임", "esx08 esx09 호스트 업타임", "esx08 호스트랑 esx09 업타임", "esx08 그리고 esx09 호스트 업타임",
    "esx08 이나 esx09 호스트 업타임", "esx08 뿐 아니라 esx09 호스트 업타임", "esx08 plus esx09 host uptime",
    "esx08 as well as esx09 host uptime", "esx08 호스트 업타임이랑 esx09 도", "esx08 랑 esx09 호스트 업타임",
    "esx08 및 esx09 호스트 업타임", "esx08 아니면 esx09 호스트 업타임", "esx08 or esx09 host uptime",
    # exclusions outside scope._EXCLUDE that no marker reads (r3-r8): main's whole table, said nothing about
    "esx08 호스트 업타임 알려줘 다른 거 말고", "esx08 는 안 보이게 호스트 업타임", "esx08 를 제하고 호스트 업타임",
    "esx08 은 놔두고 호스트 업타임", "host uptime but not esx08", "host uptime, skip esx08", "host uptime minus esx08",
    "but not esx08 host uptime", "skip esx08 host uptime", "minus esx08 host uptime", "don't show esx08 host uptime",
    "host uptime but not esx08 host", "esx08 호스트는 안 보이게 호스트 업타임", "esx08 호스트는 안보이게 호스트 업타임",
    "esx08 호스트는 보이지 않게 호스트 업타임", "esx08 호스트는 놔두고 호스트 업타임", "esx08 호스트는 제하고 호스트 업타임",
    "esx08 호스트는 숨기고 업타임", "esx08 호스트는 생략하고 호스트 업타임", "호스트 업타임 esx08 호스트는 안 보이게",
    "esx08 호스트 보이지 않게 호스트 업타임", "do not list esx08 host uptime", "esx08 호스트, esx09 호스트는 안 보이게 업타임",
    "skip the esx08 host uptime", "esx08 호스트는 화면에서 안 보이게 호스트 업타임", "esx08 호스트 화면에서 안 보이게 호스트 업타임",
    "skip esx08, esx09 host uptime", "esx08 호스트는 안 보이게 VM 업타임", "esx08 호스트는 화면에서 안 보이게 VM 업타임",
    # state negations and other words beside the name (r5-r8)
    "esx08 호스트 업타임 안 나와?", "esx08 호스트 업타임 안 보여", "esx08 호스트 업타임 왜 안 나와", "esx08 host uptime not showing?",
    "esx08 호스트 업타임 확인 못 했어", "esx08 호스트 업타임 아닌가?", "not the history, the uptime of esx08 host",
    "esx08 호스트 재부팅 안 하고 가동 시간 얼마야", "esx08 호스트 중단 없이 업타임 얼마나", "esx08 호스트 한 번도 안 꺼졌는데 업타임 얼마",
    "esx08 호스트 리부팅 못 했는데 업타임 확인", "esx08 호스트 재부팅 안 됐지? 업타임", "esx08 host, never rebooted? uptime",
    "I can't see esx08 host uptime", "why can't I see esx08 host uptime", "esx08 host uptime without reboot",
    "esx08 host is not shown, host uptime", "esx08 host not shown, host uptime",
    # name-shaped words that name nothing, and an object of another kind (r5-r6)
    "esx08 호스트 업타임 INC-1234", "esx08 호스트 업타임 vSphere8", "esxi7 esx08 호스트 업타임", "esx08 호스트 업타임 x86",
    "esx08 호스트 업타임 v8.0", "esx08 호스트 업타임 8.0U3", "esx08 호스트 업타임 2026-12-20", "esx08 호스트 업타임 A100 GPU",
    "INC-1234 건 esx08 호스트 업타임", "esx08 호스트 prod-db 업타임", "esx08 INC-1 INC-2 INC-3 INC-4 호스트 업타임",
    # the scope phrase's kind word, a kind taken out (r1 P3-1, r6 F-1): main reads the host
    "esx08 호스트의 VM 업타임", "esx08 호스트 VM 업타임", "esx08 의 VM 말고 호스트 업타임", "esx08 에서 VM 말고 호스트 업타임",
    "VM 말고 esx08 호스트 업타임", "esx08 호스트 업타임, VM 말고", "esx08 호스트 업타임 (VM 아니고)", "esx08 호스트 업타임 VM 은 빼고",
    "esx08 호스트 업타임 VM 제외", "esx08 의 VM 말고 esx08 호스트 업타임", "VM 업타임 말고 esx08 호스트 업타임",
    "VM 은 말고 ks-mgmt-cl01 호스트 업타임", "not the VMs, esx08 host uptime", "VM 말고 호스트 업타임",
    "호스트 말고 ks-ops VM 업타임", "ks-mgmt-cl01 호스트 VM 업타임")] + [(q, ALL_VMS, UptimeLab) for q in (
    "ks-prod-cl02 VM 업타임", "esx08 VM 업타임", "ks-mgmt-cl01 VM 업타임", "esx08 안 VM 업타임",
    "prod-db 그리고 ks-ops VM 업타임", "prod-db, ks-ops VM 업타임", "prod-db 가상 머신 업타임", "prod-db 가상머신 업타임",
    "prod-db 가상 머신, ks-ops 가상 머신 업타임", "prod-db 가상 머신과 ks-ops 가상 머신 업타임", "skip prod-db VM uptime",
    "prod-db VM 업타임 INC-1234", "but not esx08 VM uptime", "skip esx08 VM uptime", "esx08 은 놔두고 VM 업타임",
    "ks-mgmt-cl01 은 제하고 VM 업타임", "ks-mgmt-cl01 VM 업타임, prod-db 는 숨기고", "ks-ops VM 말고 ks-ops 업타임",
    "가상 머신 말고 esx08 호스트 업타임")] + [
    ("esx10 호스트 업타임 긴 순", ["esx09.rainbow.lab", "esx08.rainbow.lab", "esx10.rainbow.lab"], _esx10_vm_lab),
    ("ks-mgmt-cl01 및 esx10 호스트 업타임", ALL_HOSTS, _esx10_vm_lab),
    ("esx10 VM 말고 esx10 호스트 업타임", ALL_HOSTS, _esx10_vm_lab),
    ("ks-mgmt-cl01 호스트 업타임", ALL_HOSTS, _broken_relationships_lab),
    ("esx08 호스트 nfs-ds01 업타임", ALL_HOSTS, _datastore_lab),
    ("esx08 호스트 업타임 INC-1234", ALL_HOSTS, _failed_vm_list_lab)]


def _gpuhost_lab():
    """A host whose name is letters only (gpuhost): not name-shaped, so an exclusion list is cut at it."""
    lab = UptimeLab()
    h4 = T.res("h4", "gpuhost", "HostSystem")
    lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [h4]
    lab.children["c2"] = lab.children["c2"] + [h4]
    lab.SECONDS = dict(UptimeLab.SECONDS, h4=31 * 86400.0)
    return lab


def _two_domain_lab(second="esx08.other.lab"):
    """A second host whose short name (esx08.other.lab) or whole name (esx08.rainbow.lab, another vCenter) is esx08's."""
    lab = UptimeLab()
    host = T.res("h9", second, "HostSystem")
    lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [host]
    lab.children["c2"] = lab.children["c2"] + [host]
    lab.vms["h9"] = []
    lab.children["h9"] = []
    lab.SECONDS = dict(UptimeLab.SECONDS, h9=3 * 86400.0)
    return lab


def _same_name_lab():
    return _two_domain_lab("esx08.rainbow.lab")


GPU_HOSTS = ALL_HOSTS + ["gpuhost"]
DOM2_HOSTS = ["esx08.other.lab"] + ALL_HOSTS
SAME_HOSTS = ["esx08.rainbow.lab"] + ALL_HOSTS

# Sentences with an exclusion that #1131 rounds 1-12 took out of the uptime table, refused, or answered whole with a
# "not applied" line: since the r12 decision every one is main's (951a792) whole table, nothing on the first line --
# checked against main's code when written (r1131/r13 probe). QA r12 R12-1 is the reason: reading _EXCLUDE as a row
# filter also dropped esx08 from "esx08 제외하지 말고 호스트 업타임" (negated), "esx08 빼고 다 재부팅했는데 …" (another
# clause) and "host uptime, not excluding esx08". The redesign must read the sense, not the words (follow-up row).
# 12회차 결정: 제외가 든 업타임 문장도 모두 main 의 전체 표 -- 제외 낱말을 행 필터로 읽자 부정·다른 절에서도 행을 지웠다(R12-1).
EXCLUSIONS = [(q, ALL_HOSTS, UptimeLab) for q in (
    # read exclusion phrases, one name or a list with any join (r1-r11 took them out)
    "esx08 제외하고 호스트 업타임", "esx08 빼고 호스트 업타임", "esx08 말고 호스트 업타임 알려줘", "ks-mgmt-cl01 제외하고 호스트 업타임",
    "esx08, esx09 빼고 호스트 업타임", "esx08 과 esx09 제외하고 호스트 업타임", "esx08과 esx09 빼고 호스트 업타임",
    "esx08·esx09 빼고 호스트 업타임", "esx08 esx09 빼고 호스트 업타임", "esx08이랑 esx09 말고 호스트 업타임",
    "esx08 하고 esx09 빼고 호스트 업타임", "esx08 및 esx09 제외하고 호스트 업타임", "esx08, esx09 제외한 호스트 업타임 알려줘",
    "esx08 호스트, esx09 호스트 빼고 호스트 업타임", "호스트 업타임 esx08, esx09 빼고", "except esx08 and esx09 host uptime",
    "esx08을, esx09를 빼고 호스트 업타임", "esx08을 esx09를 빼고 호스트 업타임", "esx08/esx09 빼고 호스트 업타임",
    "esx08은, esx09는 빼고 호스트 업타임", "esx08는 과 esx09 제외하고 호스트 업타임", "esx08, esx09, esx10 빼고 호스트 업타임",
    "esx08 빼고 esx09 빼고 호스트 업타임", "esx08 는 빼고 호스트 업타임", "esx08 제외시키고 호스트 업타임",
    "host uptime other than esx08", "host uptime besides esx08",
    # a name found nowhere, an overlapping space-joined list (r1-r11 refused)
    "esx77 빼고 호스트 업타임", "esx77·ks-dev-cl99 빼고 호스트 업타임", "esx08, esx77 빼고 호스트 업타임",
    "ks-mgmt-cl01 esx08 말고 호스트 업타임", "ks-mgmt-cl01을 esx08 말고 호스트 업타임", "ks-mgmt-cl01, esx08 빼고 호스트 업타임",
    # a name left outside the read phrase, an unread marker (r4-r12 answered whole with a "not applied" line)
    "esx08 말고 esx09 호스트 업타임", "esx08 제외하고 ks-mgmt-cl01 호스트 업타임", "ks-mgmt-cl01 호스트 중 esx08 말고 업타임",
    "ks-mgmt-cl01 호스트 esx08 말고 업타임", "ks-mgmt-cl01은 esx08 말고 호스트 업타임", "esx08 말고 esx09, esx09 호스트 업타임",
    "esx08도 빼고 호스트 업타임", "esx08도 esx09도 빼고 호스트 업타임", "esx08, esx09 없이 호스트 업타임", "esx08 이외 호스트 업타임",
    "esx08, esx09 이외의 호스트 업타임", "esx08 아닌 호스트 업타임", "esx08 은 빼줘 호스트 업타임", "host uptime without esx08",
    "esx08 and esx09 excluded host uptime", "esx08 exclude host uptime", "esx08도 esx09도 아닌 호스트 업타임",
    "esx08이 아닌 호스트 업타임", "esx08 외 호스트 업타임", "esx08 아니고 esx09 호스트 업타임", "esx08 빼고 esx09도 빼고 호스트 업타임",
    "esx08 빼놓고 호스트 업타임", "esx08 호스트 없이 호스트 업타임", "ESX08 은 빼 줘 호스트 업타임",
    # QA r12 R12-1: the exclusion word negated, in another clause, asked about -- the reason the exclusion went
    "esx08 제외하지 말고 호스트 업타임 보여줘", "esx08 은 제외하지 말고 호스트 업타임", "esx08 빼면 안 돼, 호스트 업타임 보여줘",
    "esx08 제외 없이 호스트 업타임", "esx08 제외 안 하고 호스트 업타임", "esx08 뺀 거 말고 전체 호스트 업타임 다시",
    "host uptime, not excluding esx08", "host uptime without excluding esx08", "esx08 제외는 하지 마, 호스트 업타임",
    "esx08 제외하면 안 되고 호스트 업타임 다 보여줘", "esx08 빼고 다 재부팅했는데 호스트 업타임 보여줘",
    "유지보수에서 esx08 제외했는데 호스트 업타임", "esx08 말고 다른 호스트는 재부팅했어, 호스트 업타임 보여줘",
    "DRS 에서 esx08 빼고 돌렸는데 호스트 업타임 어때?", "esx08 빼고 재시작했으니 호스트 업타임 확인",
    "esx08 만 빼고 나머지는 재부팅했는데 호스트 업타임", "esx08 제외된 거 맞아? 호스트 업타임",
    "esx08 제외 대상인지 호스트 업타임으로 판단해줘")] + [(q, ALL_VMS, UptimeLab) for q in (
    "ks-ops, prod-db 빼고 VM 업타임", "ks-mgmt-cl01 과 ks-prod-cl02 제외하고 VM 업타임", "ks-mgmt-cl01 빼고 VM 업타임",
    "ks-prod-cl02 빼고 VM 업타임", "ks-mgmt-cl01 은 esx08 말고 VM 업타임", "esx08도 빼고 VM 업타임", "esx08 없이 VM 업타임",
    "VM uptime not excluding esx08", "ks-mgmt-cl01 은 제외하지 말고 VM 업타임")] + [
    (q, GPU_HOSTS, _gpuhost_lab) for q in (
        "gpuhost, esx08 빼고 호스트 업타임", "gpuhost 와 esx08 제외하고 호스트 업타임", "except esx08 and gpuhost host uptime",
        "esx08, gpuhost 빼고 호스트 업타임")] + [
    # Codex P2 (scope.py L527) asked a short name on two domains back; the table now leaves nothing out either way.
    (q, DOM2_HOSTS, _two_domain_lab) for q in (
        "esx08 빼고 호스트 업타임", "esx08 호스트 제외하고 호스트 업타임", "esx08, esx09 빼고 호스트 업타임",
        "esx08.rainbow.lab 빼고 호스트 업타임")] + [
    ("esx08 빼고 VM 업타임", ALL_VMS, _two_domain_lab), ("esx08 빼고 호스트 업타임", SAME_HOSTS, _same_name_lab)]


def assert_mains_table(test, q, want, lab):
    """main's whole uptime table: its rows, the plain first line, no narrowing key, no relationship read."""
    out = ask(q, lab)
    test.assertEqual(names(out), want, out)
    first = out["reply"].splitlines()[0]
    if "긴 순" not in q:   # the order phrase adds shape()'s own words, as on main
        kind = "호스트" if any(w.endswith(".lab") or w == "gpuhost" for w in want) else "가상 머신"
        test.assertEqual(first, f"{kind} {len(want)}개의 System Uptime입니다.")
    test.assertFalse([k for k in out.get("used", {}) if k in NARROWING_KEYS], out.get("used"))
    for word in ("범위", "좁히지", "대상", "제외", "읽지 못"):
        test.assertNotIn(word, first)
    test.assertFalse([u for u in lab.calls if "/relationships/" in u], lab.calls)


class TestAnExclusionIsMainsWholeTable(unittest.TestCase):
    """#1131 QA r12 decision (QA's option b): the uptime table's exclusion is off too. be4e8ae applied a read exclusion
    phrase (scope._EXCLUDE, until then only a ranking refusal) as a row filter, and it also read the exclusion word
    when negated, in another clause, asked about or a noun -- 30 corpus lines (R12-1) dropped the host the sentence
    wanted to see. Every exclusion sentence is main's whole table again; the redesign reads the sense (follow-up).
    12회차 결정: 업타임 표의 제외도 끄고 main 의 전체 표 -- 재설계는 뜻(부정·다른 절)을 보는 후속."""

    def test_the_whole_table_as_main(self):
        for q, want, make in EXCLUSIONS:
            with self.subTest(q=q, lab=make.__name__):
                assert_mains_table(self, q, want, make())

    def test_the_r12_sentences_keep_the_host_they_ask_about(self):
        # R12-1 on be4e8ae: esx08 left out of each. / be4e8ae 는 이 문장마다 esx08 을 뺐다.
        for q in ("esx08 제외하지 말고 호스트 업타임 보여줘", "esx08 빼고 다 재부팅했는데 호스트 업타임 보여줘",
                  "host uptime, not excluding esx08"):
            with self.subTest(q=q):
                self.assertIn("esx08.rainbow.lab", names(ask(q)))

    def test_a_name_condition_beside_an_exclusion_is_mains(self):
        # The name condition is main's own filter; the exclusion beside it is not applied, as on main.
        out = ask("이름에 esx08 가 들어가는 호스트 업타임, esx09 빼고")
        self.assertEqual(names(out), ["esx08.rainbow.lab"])
        self.assertEqual(out["reply"].splitlines()[0],
                         "호스트 1개의 System Uptime입니다. 조건(Filter): 이름에 'esx08' 포함(name contains).")
        self.assertFalse([k for k in out["used"] if k in NARROWING_KEYS])

    def test_a_long_exclusion_list_is_mains_table_under_the_cap(self):
        # r5-r12 quoted the excluded or unread names on the first line (cut by scope.few); main's table quotes none.
        for n, q in ((100, "{} 빼고 호스트 업타임"), (40, "esx08 빼고 {} 호스트 업타임")):
            with self.subTest(n=n):
                lab, hosts = _many_hosts(n)
                out = ask(q.format((", " if n == 100 else " ").join(hosts)), lab)
                self.assertTrue(out["reply"].startswith(f"호스트 {n + 3}개의 System Uptime입니다."), out["reply"][:80])
                self.assertNotIn("제외", out["reply"].splitlines()[0])
                self.assertFalse([k for k in out["used"] if k in NARROWING_KEYS])
                self.assertLessEqual(T.wire_len(out), 2800)

    def test_the_exclusion_helpers_of_the_table_are_gone(self):
        # Only the capacity overlap check is left of excluded_members (QA r13 R13-3): its refusals of an ambiguous or
        # unfound name reached no answer once the table stopped dropping rows (r12).
        lab = UptimeLab()
        self.assertFalse(hasattr(scope, "excluded_members"))
        self.assertIsNone(asyncio.run(scope.excluded_overlap(T.service(lab), "esx08 빼고")))
        self.assertIsNone(asyncio.run(scope.excluded_overlap(T.service(lab), "esx08 esx09 빼고")))
        got = asyncio.run(scope.excluded_overlap(T.service(lab), "ks-mgmt-cl01 esx08 빼고"))
        self.assertIn("범위인지 함께 뺄 이름인지 정하지 못했습니다", got["suggested_reply"])
        # What the overlap check keeps from excluded_members: a comma or "과" says both go (no overlap question), and
        # an exclusion not read is left to the route (the list is not judged). Both survived mutation before.
        for q in ("ks-mgmt-cl01, esx08 빼고", "gpuhost, ks-mgmt-cl01 esx08 빼고", "ks-mgmt-cl01 esx08 빼고 esx09 없이 남은 기간"):
            with self.subTest(q=q):
                self.assertIsNone(asyncio.run(scope.excluded_overlap(T.service(lab), q)))
        self.assertNotIn("scope_note", ToolService._catalog_reply.__code__.co_varnames)


class TestAScopeOrTargetSaidIsMainsWholeTable(unittest.TestCase):
    """#1131 admin decision 4 (2026-12-20): the uptime table's scope narrowing (#1127 -- a cluster, a host's VMs) and
    target narrowing (a name that is the asked kind itself) are off. Over eleven QA rounds each new form gave a new P2,
    the last one Codex's on e21b33c: "ks-mgmt-cl01 및 esx10 호스트 업타임" answered cl01's hosts and dropped esx10 without
    a word. These sentences are main's (951a792) answer again -- the whole table, nothing said on the first line, no
    relationship read -- until the redesign (a follow-up row of docs/changes/2026-12-20-qa-956-followups.md). One name
    alone goes main's uptime.named() way, untouched; in this lab that is the whole table too, as on main.
    결정 4: 범위·대상 좁히기를 끄고 main 의 전체 표로 돌린다(재설계는 후속)."""

    def test_the_whole_table_as_main(self):
        for q, want, make in MAINS:
            with self.subTest(q=q, lab=make.__name__):
                lab = make()
                out = ask(q, lab)
                self.assertEqual(names(out), want, out)
                first = out["reply"].splitlines()[0]
                if "긴 순" not in q:   # the order phrase adds shape()'s own words, as on main
                    self.assertEqual(first, f"{'호스트' if want == ALL_HOSTS else '가상 머신'} {len(want)}개의 System Uptime입니다.")
                self.assertFalse([k for k in out.get("used", {}) if k in NARROWING_KEYS], out.get("used"))
                for word in ("범위", "좁히지", "대상", "제외", "읽지 못"):
                    self.assertNotIn(word, first)
                self.assertFalse([u for u in lab.calls if "/relationships/" in u], lab.calls)

    def test_the_codex_p2_sentence_keeps_the_named_host(self):
        # e21b33c answered esx08 and esx09 (cl01's hosts) and left out esx10, the host the sentence named.
        for make in (UptimeLab, _esx10_vm_lab):
            with self.subTest(lab=make.__name__):
                out = ask("ks-mgmt-cl01 및 esx10 호스트 업타임", make())
                self.assertIn("esx10.rainbow.lab", names(out))
                self.assertEqual(names(out), ALL_HOSTS)

    def test_the_order_and_count_are_of_the_whole_fleet(self):
        # esx10 (ks-prod-cl02) has the longest uptime of all: with no scope read, the top 1 is the fleet's, as on main.
        lab = UptimeLab()
        lab.SECONDS = dict(UptimeLab.SECONDS, h3=120 * 86400.0)
        out = ask("ks-mgmt-cl01 호스트 업타임 긴 순 1대", lab)
        self.assertEqual(names(out), ["esx10.rainbow.lab"])
        self.assertEqual(out["used"].get("uptime_top"), 1)
        self.assertIn("읽은 3개 중 1개", out["reply"].splitlines()[0])

    def test_a_partial_list_read_changes_nothing(self):
        with mock.patch.object(scope, "PAGE", 2), mock.patch.object(scope, "MAX_PAGES", 1):
            out = ask("esx08 호스트 업타임 INC-1234")
        self.assertEqual(names(out), ALL_HOSTS)
        self.assertFalse([k for k in out.get("used", {}) if k in NARROWING_KEYS])

    def test_the_narrowing_helpers_are_gone(self):
        # The allow list and its kind re-reading went with the narrowing (decision 4) -- not left behind as dead code.
        for gone in ("unread_words", "names_itself", "inner_kind", "without_chosen_kinds", "without_read_exclusions"):
            self.assertFalse(hasattr(uptime, gone), gone)
        self.assertNotIn("whole_list", scope.resolve.__code__.co_varnames)


class TestTheExclusionListIsRead(unittest.TestCase):
    """#1131 QA P2-1: _EXCLUDE reads a list of names, not the name right before 빼고/제외/말고. The ranking refusal and
    the capacity routes use it; the uptime table does not since the r12 decision (TestAnExclusionIsMainsWholeTable)."""

    def test_excluded(self):
        self.assertEqual(scope.excluded("esx08, esx09 빼고"), ["esx08", "esx09"])
        self.assertEqual(scope.excluded("esx08 과 esx09 제외하고"), ["esx08", "esx09"])
        self.assertEqual(scope.excluded("esx08이랑 esx09 말고"), ["esx08", "esx09"])
        self.assertEqual(scope.excluded("VM esx08 빼고"), ["esx08"])
        self.assertEqual(scope.excluded("esx08을, esx09를 빼고"), ["esx08", "esx09"])
        self.assertEqual(scope.excluded("ks-mgmt-cl01은 esx08 말고"), ["esx08"])
        self.assertEqual(scope.excluded("esx08 말고 esx09 호스트"), ["esx08"])
        self.assertEqual(scope.excluded("ks-mgmt-cl01 호스트 esx08 말고"), ["esx08"])
        self.assertEqual(scope.excluded("ks-mgmt-cl01 호스트 중 esx08 말고"), ["esx08"])
        self.assertEqual(scope.excluded("esx08/esx09 빼고"), ["esx08", "esx09"])
        self.assertEqual(scope.excluded("esx08은, esx09는 빼고"), ["esx08", "esx09"])
        self.assertEqual(scope.without_excluded("esx08, esx09 빼고 호스트 업타임").split(), ["호스트", "업타임"])

    def test_the_ranking_refusal_names_every_listed_name(self):
        out = ask("esx08, esx09 빼고 CPU 사용률 높은 VM 5개")
        self.assertNotIn("reply", out)
        self.assertIn("'esx08, esx09' 를 뺀 VM 순위", out["suggested_reply"])

    def test_a_letters_only_item_cuts_the_list(self):
        # "gpuhost" is not name-shaped, so the list is read from esx08 on and the cut word is what is not read.
        self.assertEqual(scope.unread_exclusion("gpuhost, esx08 빼고"), ("name", "gpuhost"))
        # A kind word before the join is no cut name.
        self.assertEqual(scope.unread_exclusion("VM, esx08 빼고 호스트 업타임"), ("", ""))


class TestAnUnreadExclusionIsRefusedInARanking(unittest.TestCase):
    """#1131 QA r2 P2-A: an exclusion outside _EXCLUDE's closed list left the name in the sentence, and the ranking
    narrowed to the very name to leave out. A marker left beside a name: the ranking route refuses (the uptime table
    is main's whole table since the r12 decision)."""

    def test_rankings(self):
        for q in ("esx08도 빼고 CPU 사용률 높은 VM 5개", "esx08 없이 CPU 사용률 높은 VM 5개", "esx08 이외의 VM 중 CPU 사용률 상위 3개"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("reply", out, out)
                self.assertIn("뺄 이름을 읽지 못했습니다", out["suggested_reply"])

    def test_unread_exclusion(self):
        self.assertEqual(scope.unread_exclusion("esx08도 빼고 호스트 업타임"), ("marker", "빼"))
        self.assertEqual(scope.unread_exclusion("esx08, esx09 없이 호스트 업타임"), ("marker", "없이"))
        self.assertEqual(scope.unread_exclusion("esx08도 esx09도 아닌 호스트"), ("marker", "아닌"))
        self.assertEqual(scope.unread_exclusion("host uptime without esx08"), ("marker", "without"))
        self.assertEqual(scope.unread_exclusion("esx08 호스트 없이 호스트 업타임"), ("marker", "없이"))
        # Read exclusions, a kind taken out, no name left, a marker word inside a name, other senses: none.
        for q in ("esx08, esx09 빼고 호스트 업타임", "esx08 제외시키고 호스트 업타임", "VM 말고 ks-mgmt-cl01 호스트 업타임",
                  "esx08 빼고", "gpuhost 빼고 호스트 업타임", "ks-without01 호스트 업타임", "ks-except-02 호스트 업타임",
                  "esx08 아니면 esx09", "esx08 업타임 정상이야 아니야?", "esx08 아닌지 확인", "esx08 재부팅 없이 며칠 켜져 있었어?",
                  "esx08 예외의 업타임", "esx08 외부 업타임", "esx08 호스트 업타임", "VM 말고 ks-mgmt-cl01 호스트 업타임"):
            with self.subTest(q=q):
                self.assertEqual(scope.unread_exclusion(q), ("", ""))


class TestTheCapacityRouteRefusesAnOverlappingList(unittest.TestCase):
    """#1131 QA r2 P3-A: "ks-mgmt-cl01 esx08 빼고 남은 기간" read both names as excluded and gave every cluster (main gave
    ks-mgmt-cl01): refused."""

    def test_refused(self):
        for q in ("ks-mgmt-cl01 esx08 빼고 남은 기간", "ks-mgmt-cl01 esx08 빼고 VM 몇 대 더 올릴 수 있어?",
                  "ks-mgmt-cl01 esx08 말고 메모리 남은 기간"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("reply", out, out)
                self.assertIn("범위인지 함께 뺄 이름인지 정하지 못했습니다", out["suggested_reply"])

    def test_no_overlap_is_not_refused(self):
        for q in ("ks-mgmt-cl01 남은 기간", "esx08 esx09 빼고 남은 기간"):
            with self.subTest(q=q):
                self.assertNotIn("범위인지 함께 뺄", str(ask(q)))

    def test_no_overlap_is_read_past_a_name_not_found_once(self):
        # Where the removed ambiguous/unfound refusals stopped (R13-3), the overlap check still stops: a later
        # overlapping pair is not refused as an overlap, so these lists keep c1b8970's answer -- the refusal of a list
        # naming a cluster. With the stop gone, "esx99 ks-mgmt-cl01 esx08" and a DOM2-style "esx08 ks-mgmt-cl01 esx09"
        # would get the overlap refusal instead.
        lab = UptimeLab()
        other = T.res("h6", "esx08.other.lab", "HostSystem")
        lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [other]
        lab.children["c2"] = lab.children["c2"] + [other]
        lab.children["h6"] = []
        svc = T.service(lab)
        for q in ("esx99 ks-mgmt-cl01 esx08 빼고", "esx08 ks-mgmt-cl01 esx09 빼고"):
            with self.subTest(q=q):
                self.assertTrue(scope._excluded_lists(q)[0][1], "a space-joined list")
                self.assertIsNone(asyncio.run(scope.excluded_overlap(svc, q)))
                got = asyncio.run(capacity.overlap_refusal(svc, q))
                self.assertIn("names a cluster", got["detail"])
                self.assertIn("'ks-mgmt-cl01' 은(는) 클러스터", got["suggested_reply"])
        self.assertIsNotNone(asyncio.run(scope.excluded_overlap(svc, "esx09 ks-mgmt-cl01 esx08 빼고")))


class TestANameConditionIsNoScope(unittest.TestCase):
    """Codex #1131 P2: the word of "이름에 esx08 가 들어가는" was read as the host esx08 itself before the filter ran, so
    esx08-backup was left out of a "contains esx08" table."""

    def lab(self):
        lab = UptimeLab()
        lab.SECONDS = dict(UptimeLab.SECONDS, h4=10 * 86400.0)
        h4 = T.res("h4", "esx08-backup.rainbow.lab", "HostSystem")
        lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [h4]
        lab.children["c2"] = lab.children["c2"] + [h4]
        return lab

    def test_contains_and_prefix_keep_every_match(self):
        for q in ("이름에 esx08 가 들어가는 호스트 업타임", "esx08 로 시작하는 호스트 업타임"):
            with self.subTest(q=q):
                out = ask(q, self.lab())
                self.assertEqual(sorted(names(out)), ["esx08-backup.rainbow.lab", "esx08.rainbow.lab"], out)
                self.assertNotIn("범위(Scope)", out["reply"])

    def test_a_scope_said_beside_the_condition_is_mains(self):
        # Decision 4: no scope read -- the condition over every host, as on main (r1-r11: esx08 alone, in cl01).
        out = ask("ks-mgmt-cl01 의 이름에 esx08 가 들어가는 호스트 업타임", self.lab())
        self.assertEqual(sorted(names(out)), ["esx08-backup.rainbow.lab", "esx08.rainbow.lab"])
        self.assertNotIn("범위", out["reply"].splitlines()[0])


class TestAnUptimeWordJoinedToAnotherIsMains(unittest.TestCase):
    """QA r13 R13-1: uptime.said removed words that looked like names before looking for the uptime word, and a word
    joined to the uptime word ("vm-uptime", "VM_uptime", the statKey "sys|uptime_latest") went with them -- main's uptime
    table became a name/state list, no_match or invalid_arguments. The guard is gone (decision r13): each is main's table.
    "app-uptime VM 조회" is main's table too -- main's known defect, redesigned as a follow-up that drops a word only when
    the inventory has that name. / 붙은 업타임 낱말은 main 의 업타임 표 -- 이름 속 낱말 판정은 후속."""

    def test_the_joined_word_is_mains_uptime_table(self):
        lab = UptimeLab()
        lab.kinds["VirtualMachine"] = lab.kinds["VirtualMachine"] + [T.res("v8", "app-uptime", "VirtualMachine")]
        for q, head in (("vm-uptime 보여줘", "가상 머신 "), ("host-uptime 보여줘", "호스트 "), ("VM_uptime 조회", "가상 머신 "),
                        ("vm_uptime 목록", "가상 머신 "), ("sys|uptime_latest VM", "가상 머신 "),
                        ("app-uptime VM 조회", "가상 머신 "), ("app-uptime VM 업타임", "가상 머신 ")):
            with self.subTest(q=q):
                first = ask(q, lab).get("reply", "").splitlines()[0]
                self.assertTrue(first.startswith(head), first)
                self.assertIn("개의 System Uptime입니다.", first)

    def test_the_guard_is_gone(self):
        for gone in ("said", "is_column"):
            self.assertFalse(hasattr(uptime, gone), gone)

    def test_without_excluded(self):
        self.assertEqual(scope.without_excluded("esx08 제외하고 ks-mgmt-cl01 호스트 업타임").split(),
                         ["하고", "ks-mgmt-cl01", "호스트", "업타임"])


class MemLab(UptimeLab):
    """UptimeLab with memory values, so "CPU 말고 메모리" rankings have an answer."""

    def __init__(self):
        super().__init__()
        self.latest["mem|usage_average"] = {"v1": 10.0, "v2": 80.0, "v3": 50.0, "v7": 20.0,
                                            "h1": 61.0, "h2": 33.0, "h3": 44.0}
        self.latest["cpu|usage_average"].update({"h1": 12.0, "h2": 55.0, "h3": 70.0})


class TestAMarkerNotOnANameIsNoRefusal(unittest.TestCase):
    """#1131 QA r3 P2-B: round 2 refused whenever a marker and a name were anywhere in the sentence, so a scoped ranking
    whose 말고/빼고/제외/외에/except/without points at a metric or attribute was refused where main ranked. A marker counts
    only when attached to a name (Korean "name (kind) (particle) marker", English "marker name")."""

    VM_MEM = ("ks-mgmt-cl01 의 VM 중 CPU 말고 메모리 사용률 높은 순",
              "ks-mgmt-cl01 에서 메모리 사용률 높은 VM 5개, CPU 는 빼고",
              "ks-mgmt-cl01 에서 메모리 사용률 높은 VM 5개 CPU 제외",
              "ks-mgmt-cl01 의 VM 중 CPU 외에 메모리 사용률 높은 순",
              "ks-mgmt-cl01 의 VM 중 메모리 사용률 높은 순, 템플릿 제외",
              "ks-mgmt-cl01 의 VM 중 메모리 사용률 높은 순 without templates",
              "ks-mgmt-cl01 의 VM 중 메모리 사용률 높은 순 (vCLS 빼고)",
              # Neighbour kept from main: a kind taken out in brackets.
              "ks-mgmt-cl01 VM 메모리 사용률 상위 5개 (꺼진 VM 제외)")

    def _same_as_plain(self, q, plain):
        out, want = ask(q, MemLab()), ask(plain, MemLab())
        self.assertIn("reply", out, out)
        self.assertEqual(out["reply"].splitlines()[0], want["reply"].splitlines()[0])
        self.assertEqual(out["reply"].splitlines()[1:], want["reply"].splitlines()[1:])

    def test_vm_rankings_by_memory_in_a_cluster(self):
        for q in self.VM_MEM:
            with self.subTest(q=q):
                self._same_as_plain(q, "ks-mgmt-cl01 의 VM 중 메모리 사용률 높은 순")
                self.assertIn("ks-mgmt-cl01 의 VM", ask(q, MemLab())["reply"].splitlines()[0])

    def test_host_and_cpu_rankings(self):
        for q, plain in (("esx08 에서 CPU 말고 메모리 사용률 높은 VM 3개", "esx08 에서 메모리 사용률 높은 VM 3개"),
                         ("ks-mgmt-cl01 호스트 중 CPU 말고 메모리 높은 순", "ks-mgmt-cl01 호스트 중 메모리 높은 순"),
                         ("ks-mgmt-cl01 에서 VM 말고 호스트 메모리 높은 순", "ks-mgmt-cl01 호스트 중 메모리 높은 순"),
                         ("ks-mgmt-cl01 의 호스트 중 메모리 사용률 높은 순, 유지보수 모드 아닌 것",
                          "ks-mgmt-cl01 호스트 중 메모리 높은 순"),
                         ("ks-mgmt-cl01 에서 CPU 사용률 높은 VM top 5 except powered off",
                          "ks-mgmt-cl01 에서 CPU 사용률 높은 VM top 5")):
            with self.subTest(q=q):
                self._same_as_plain(q, plain)

    def test_a_host_named_beside_a_metric_marker_is_not_refused(self):
        for q in ("esx08 호스트 CPU 말고 메모리 사용률 추이", "esx08 호스트 메모리 사용률 추이 CPU 말고",
                  "esx08 호스트 메모리 사용률 지난주 말고 오늘", "호스트 esx08 CPU 말고 메모리 추이"):
            with self.subTest(q=q):
                self.assertNotIn("뺄 이름을 읽지 못했습니다", str(ask(q, MemLab())))

    def test_a_marker_after_other_words_is_no_name_exclusion(self):
        # "다른 거 말고" takes out "the other things", not esx08 (QA r3 P3-G): no refusal, and nothing excluded or
        # said -- main's whole table (decision 4: no target narrowing).
        out = ask("esx08 호스트 업타임 알려줘 다른 거 말고")
        self.assertEqual(names(out), ALL_HOSTS)
        self.assertEqual(out["reply"].splitlines()[0], "호스트 3개의 System Uptime입니다.")

    def test_unread_exclusion_is_attached(self):
        for q in self.VM_MEM + ("ks-mgmt-cl01 의 VM 중 CPU 말고 메모리 사용률 높은 순", "호스트 esx08 CPU 말고 메모리 추이",
                                "esx08 호스트 업타임 알려줘 다른 거 말고", "esx08 의 VM 업타임 꺼진 거 빼고"):
            with self.subTest(q=q):
                self.assertEqual(scope.unread_exclusion(q), ("", ""))
        # Attached: after a name (with a kind word, a particle, or inside an explicitly joined list), or English
        # "marker name" anywhere in the sentence -- also after an earlier word the English scan must not swallow.
        for q, said in (("esx08 이외 호스트 업타임", "이외"), ("esx08이 아닌 호스트 업타임", "아닌"),
                        ("esx08, gpuhost 빼고 호스트 업타임", "빼"), ("gpuhost 와 esx08 없이 호스트 업타임", "없이"),
                        ("host uptime without esx08", "without"), ("esx08 and esx09 excluded host uptime", "excluded"),
                        ("esx08 호스트도 빼고 업타임", "빼")):
            with self.subTest(q=q):
                self.assertEqual(scope.unread_exclusion(q), ("marker", said))


class TestAListCutAtAProductWordIsNotANameCut(unittest.TestCase):
    """The word before an explicit join that cuts the list is a name only when it is no product/metric word
    (_CUT_BEFORE with _NOT_NAME): "CPU 랑 esx08 빼고" is esx08 taken out, not a list cut at 'CPU'."""

    def test_the_ranking_refusal_names_the_host_not_cpu(self):
        out = ask("ks-mgmt-cl01 의 VM 중 메모리 사용률 높은 순, CPU 랑 esx08 빼고", MemLab())
        self.assertNotIn("reply", out, out)
        self.assertIn("'esx08' 를 뺀", out["suggested_reply"])
        self.assertNotIn("'CPU'", out["suggested_reply"])


class TestTheCapacityRouteRefusesAListWithACluster(unittest.TestCase):
    """#1131 QA r3 P3-F: an exclusion list naming a cluster cannot be applied to a cluster's capacity figure --
    pick_clusters only avoids picking the excluded name. Read as all excluded, "ks-prod-cl02 esx08 빼고 남은 기간" gave
    every cluster (main: cl02) and "ks-mgmt-cl01, esx08 빼고" kept cl01 without a word: refused."""

    def test_refused(self):
        for q, said in (("ks-prod-cl02 esx08 빼고 남은 기간", "ks-prod-cl02"),
                        ("ks-mgmt-cl01, esx08 빼고 남은 기간", "ks-mgmt-cl01"),
                        ("ks-mgmt-cl01, ks-prod-cl02 빼고 여유 용량", "ks-mgmt-cl01, ks-prod-cl02"),
                        ("ks-prod-cl02 과 esx08 빼고 VM 몇 대 더 올릴 수 있어?", "ks-prod-cl02")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("reply", out, out)
                self.assertIn("클러스터 용량·남은 기간은 이 서버가 아직 계산하지 못합니다", out["suggested_reply"])
                self.assertIn(f"'{said}' 은(는) 클러스터", out["suggested_reply"])

    def test_a_host_list_and_one_name_keep_their_route(self):
        for q in ("esx08, esx09 빼고 메모리 언제 부족해져?", "esx08 과 esx09 제외하고 호스트 메모리 남은 기간",
                  "ks-mgmt-cl01 남은 기간", "esx08 빼고 남은 기간"):
            with self.subTest(q=q):
                self.assertNotIn("계산하지 못합니다", str(ask(q)))

    def test_the_overlap_refusal_on_every_capacity_route(self):
        # Runway, VM fit and headroom each check the overlapping list (mutation r3 #20 left headroom unchecked). The
        # headroom route takes no sentence with an esx-shaped name (asks_for_headroom), so the overlapping host here is
        # named otherwise.
        lab = UptimeLab()
        node = T.res("h5", "node01.rainbow.lab", "HostSystem")
        lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [node]
        lab.children["c1"] = lab.children["c1"] + [node]
        for q in ("ks-mgmt-cl01 node01 빼고 남은 기간", "ks-mgmt-cl01 node01 빼고 VM 몇 개 더 들어가",
                  "ks-mgmt-cl01 node01 빼고 여유 용량", "ks-mgmt-cl01 node01 빼고 남은 용량"):
            with self.subTest(q=q):
                out = ask(q, lab)
                self.assertNotIn("reply", out, out)
                self.assertIn("범위인지 함께 뺄 이름인지 정하지 못했습니다", out["suggested_reply"])


class TestTheCapacityRouteSaysAnExclusionNotApplied(unittest.TestCase):
    """#1131 QA r4 P3-b: a host exclusion cannot be taken out of a cluster's Operations figure, and "esx08, esx09 빼고 남은
    기간" gave every cluster with no word about it (one host, "esx08 빼고", as main). The table stays; the first line says
    the exclusion was not applied."""

    def test_said_on_the_first_line(self):
        lab = UptimeLab()
        node = T.res("h5", "node01.rainbow.lab", "HostSystem")
        lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + [node]
        lab.children["c1"] = lab.children["c1"] + [node]
        for q, said in (("esx08, esx09 빼고 남은 기간", "esx08, esx09"),
                        ("esx08 과 esx09 제외하고 남은 기간", "esx08, esx09"),
                        ("esx08 빼고 남은 기간", "esx08"),
                        ("esx08 빼고 VM 몇 대 더 올릴 수 있어?", "esx08"),
                        ("node01 빼고 여유 용량", "node01"),
                        ("ks-mgmt-cl01 빼고 남은 기간", "ks-mgmt-cl01")):
            with self.subTest(q=q):
                out = ask(q, lab)
                self.assertEqual(names(out), ["클러스터(Cluster)", "ks-mgmt-cl01", "ks-prod-cl02"])
                self.assertIn(f"제외 '{said}' 은(는) 클러스터 단위 값에 적용하지 않음", out["reply"].splitlines()[0])
                self.assertEqual(out["used"]["exclusion_not_applied"], said.split(", "))

    def test_an_exclusion_applied_or_none_is_not_said(self):
        for q in ("ks-mgmt-cl01 빼고 ks-prod-cl02 남은 기간", "남은 기간", "ks-mgmt-cl01 남은 기간",
                  "VM 몇 대 더 올릴 수 있어?", "클러스터 여유 용량"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("적용하지 않음", str(out))
                self.assertNotIn("exclusion_not_applied", out.get("used", {}))



def _many_hosts(n):
    lab = UptimeLab()
    hosts = [T.res(f"b{i}", f"esx{i:03d}.big.lab", "HostSystem") for i in range(n)]
    lab.kinds["HostSystem"] = lab.kinds["HostSystem"] + hosts
    lab.children["c2"] = lab.children["c2"] + hosts
    lab.SECONDS = dict(UptimeLab.SECONDS, **{f"b{i}": (i + 1) * 86400.0 for i in range(n)})
    return lab, [h["resourceKey"]["name"] for h in hosts]


class TestALongListOfNamesIsCut(unittest.TestCase):
    """#1131 QA r5 N-2: the capacity "not applied" line quoted every name, and 60 excluded names put the reply
    over the 2,800 cap (2,855) -- the line is added after the table is fitted. The first names and the count of the rest."""

    def test_the_exclusion_not_applied_line(self):
        lab, hosts = _many_hosts(60)
        out = ask(", ".join(hosts) + " 빼고 남은 기간", lab)
        self.assertIn(f"제외 '{', '.join(hosts[:3])} 외 57개' 은(는) 클러스터 단위 값에 적용하지 않음",
                      out["reply"].splitlines()[0])
        self.assertEqual(out["used"]["exclusion_not_applied"], hosts[:3])
        self.assertEqual(out["used"]["exclusion_not_applied_count"], 60)
        self.assertLessEqual(T.wire_len(out), 2800)
        self.assertNotIn(hosts[3], json.dumps(out, ensure_ascii=False))

    def test_three_or_fewer_are_quoted_whole(self):
        self.assertEqual(scope.few(["a", "b", "c"]), "a, b, c")
        self.assertEqual(scope.few(["a", "b", "c", "d"]), "a, b, c 외 1개")
        self.assertEqual(scope.few_used("k", ["a", "b"]), {"k": ["a", "b"]})


class TestCapacityExclusionOfANameOnSeveralClusters(unittest.TestCase):
    """Mutation r5 M7: `any(rid in picked ...)` -> `all` survived. A short name that matches two clusters (another vCenter's
    ks-mgmt-cl01.vc2.lab) with one of them still in the table: the exclusion was not applied and that is said."""

    def test_said_when_one_of_the_matches_stays(self):
        lab = UptimeLab()
        lab.kinds["ClusterComputeResource"] = lab.kinds["ClusterComputeResource"] + [
            T.res("c3", "ks-mgmt-cl01.vc2.lab", "ClusterComputeResource")]
        lab.children["c3"] = []
        out = ask("ks-mgmt-cl01 빼고 ks-mgmt-cl01.vc2.lab 클러스터 남은 기간", lab)
        self.assertIn("제외 'ks-mgmt-cl01' 은(는) 클러스터 단위 값에 적용하지 않음", out["reply"].splitlines()[0])
        self.assertEqual(out["used"]["exclusion_not_applied"], ["ks-mgmt-cl01"])


if __name__ == "__main__":
    unittest.main()
