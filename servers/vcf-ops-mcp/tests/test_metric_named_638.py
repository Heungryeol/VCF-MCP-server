"""#638 (plan A) -- "esx08 지난 24시간 CPU 사용률 추이 VMkernel" → VM esx08-holodeck-911 의 값이 머리줄 "esx08 CPU 사용률" 로 나갔다.

지표 경로(_metric_core)는 대상 고르기에서 종류 힌트를 이름 일치보다 먼저 보고, 고른 객체의 이름을 검사하지 않았다. "VMkernel"
안의 "vm" 이 VM 힌트가 되어 접두어만 같은 VM 이 뽑혔고, 그 VM 의 숫자가 물은 이름으로 나갔다 -- 오류가 아니라 다른 객체의 값.
느려짐·히트맵·패킷 드롭(#623·#636)과 같은 규칙을 지표 답에도 둔다: 물은 이름(같거나 FQDN 의 호스트 부분)의 객체 안에서만 고르고,
맞는 것이 없으면 not_found(가장 가까운 이름), 말한 종류와 다른 종류면 첫 줄에 밝히고, 후보 목록이 잘렸으면 "없다" 고 단정하지 않는다.
The metric path ranked the kind hint above the name and never checked the picked name: "vm" inside "VMkernel" picked a VM
that only shares the prefix, and its numbers went out under the asked name. The slowdown rule (#623 / #636) now applies.
"""
from __future__ import annotations

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_slowdown import NOW, LabClient, lab_service, run        # noqa: E402
from product_mcp.tools import wire_len                             # noqa: E402

# (id, name, kind, adapter) -- 159's names; the VMs come before the host, the order that failed.
INVENTORY = [
    ("v911", "esx08-holodeck-911", "VirtualMachine", "VMWARE"),
    ("v912", "esx08-holodeck-912", "VirtualMachine", "VMWARE"),
    ("tn8", "esx08.rainbow.lab", "TransportNode", "NSXTAdapter"),
    ("d8", "esx08.rainbow.lab_EUI.3", "Vsan2Disk", "VirtualAndPhysicalSANAdapter"),
    ("ds8", "esx08-local-ds", "Datastore", "VMWARE"),
    ("h8", "esx08.rainbow.lab", "HostSystem", "VMWARE"),
    ("cl1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE"),
    ("dsc", "ks-mgmt-cl01-ds-vsan01", "Datastore", "VMWARE"),
    ("vsc", "sc-fill01", "VirtualMachine", "VMWARE"),
    # a test sentence's name that only a longer VM name contains (the one change in the repo's own sentences)
    ("vp1", "prod-web-01", "VirtualMachine", "VMWARE"),
]
VSAN_PARENT = {"identifier": "vsc1", "resourceKey": {"name": "vSAN Cluster(ks-mgmt-cl01)",
               "resourceKindKey": "VirtualSANDCCluster", "adapterKindKey": "VirtualAndPhysicalSANAdapter"}}
_STATS = re.compile(r"/resources/([^/?]+)/stats")


class MetricLab(LabClient):
    """Operations' name filter as 159 showed it (every resource whose name contains the asked text; with a
    resourceKind, that kind only), the vSAN datastore's parent, and a series for any key a stats GET asks for.
    `limit` cuts the name lookup like Operations does and says so (`showing`, through the invoker)."""

    inventory = INVENTORY

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read = []           # resource ids whose stats were read

    async def send(self, prepared):
        url = str(prepared.url)
        if prepared.method != "GET":
            return await super().send(prepared)
        self.calls.append((prepared.method, url))
        if "/relationships" in url:
            return 200, {"resourceList": [VSAN_PARENT] if "/resources/dsc/" in url else []}, {}
        m = _STATS.search(url)
        if m:
            self.read.append(m.group(1))
            q = prepared.query or {}
            first = (lambda v: int(v[0] if isinstance(v, list) else v))
            begin, end = first(q.get("begin") or NOW - 86400000), first(q.get("end") or NOW)
            step = max(1, (end - begin) // 24)
            ts = [begin + (i + 1) * step for i in range(24)]
            stats = [{"statKey": {"key": k}, "timestamps": ts, "data": [10.0 + i % 5 for i in range(24)]}
                     for k in (q.get("statKey") or [])]
            return 200, {"values": [{"resourceId": m.group(1), "stat-list": {"stat": stats}}]}, {}
        q = prepared.query or {}
        asked = (q.get("name") or [""])[0].lower()
        kind = q.get("resourceKind")
        kind = kind[0] if isinstance(kind, list) else kind
        if not asked and not kind:
            return 200, {"resourceList": []}, {}
        # A lookup by kind alone lists that kind (the datastore and vSAN routes ask for it).
        rows = [{"identifier": rid, "resourceKey": {"name": n, "resourceKindKey": k, "adapterKindKey": a}}
                for rid, n, k, a in self.inventory if asked in n.lower() and kind in (None, k)]
        return 200, {"resourceList": rows}, {}


def ask(question, name="", cap=None, inventory=None):
    client = MetricLab()
    if inventory is not None:
        client.inventory = inventory
    svc = lab_service(client)
    if cap:
        svc.config.max_response_chars = cap
    return run(svc.query(question, name=name)), client


def text(out):
    return out.get("reply") or out.get("suggested_reply") or ""


class TestTheReportedSentences(unittest.TestCase):
    def test_a_kind_word_inside_vmkernel_no_longer_reads_the_vm(self):
        out, client = ask("esx08 지난 24시간 CPU 사용률 추이 VMkernel")
        self.assertEqual(client.read, ["h8"], out)
        self.assertEqual(out["used"]["resolved_kind"], "HostSystem")
        # the head names the object read; "VMkernel" is not a stated kind, so there is no kind line
        self.assertTrue(text(out).startswith("esx08.rainbow.lab CPU 사용률, 기간(period)"), text(out)[:120])
        self.assertNotIn("holodeck", text(out))

    def test_the_same_sentence_without_the_word_answers_the_same_host(self):
        plain, c1 = ask("esx08 지난 24시간 CPU 사용률 추이")
        noisy, c2 = ask("esx08 지난 24시간 CPU 사용률 추이 VMkernel")
        self.assertEqual(c1.read, c2.read)
        self.assertEqual(text(plain).split("\n")[0], text(noisy).split("\n")[0])

    def test_a_stated_vm_that_is_only_a_host_says_so_on_line_one(self):
        out, client = ask("esx08 VM 지난 24시간 CPU 사용률 추이")
        self.assertEqual(client.read, ["h8"], out)
        self.assertEqual(text(out).split("\n")[0], "'esx08' 이름의 VM 은 없어 호스트 esx08.rainbow.lab 의 값입니다.")

    def test_the_kind_line_sits_above_the_time_filter_label(self):
        out, client = ask("esx08 VM 업무 시간 CPU 사용률 지난 7일")
        self.assertEqual(client.read, ["h8"], out)
        lines = text(out).split("\n")
        self.assertEqual(lines[0], "'esx08' 이름의 VM 은 없어 호스트 esx08.rainbow.lab 의 값입니다.")
        self.assertTrue(lines[2].startswith("시간대 조건(time filter)"), lines[:3])

    def test_the_kind_line_keeps_the_answer_under_the_cap(self):
        for cap in (2800, 1500, 1000):
            with self.subTest(cap=cap):
                out, _ = ask("esx08 VM 지난 24시간 CPU 사용률 추이", cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(text(out).startswith("'esx08' 이름의 VM 은 없어"))

    def test_the_tool_with_the_name_argument_takes_the_same_rule(self):
        out, client = ask("지난 24시간 CPU 사용률 추이 VMkernel", name="esx08")
        self.assertEqual(client.read, ["h8"], out)


class TestNoOtherObjectsNumbers(unittest.TestCase):
    def test_a_name_piece_that_fits_no_object_is_never_answered_under_the_piece(self):
        # 안 A 는 not_found 였다. #638 되묻기 뒤: 시작하는 후보 둘이면 되묻기(값 없음), 하나면 그 이름을 첫 줄에 밝히고 그 객체의 값,
        # 시작하는 것도 없으면 not_found. 어느 쪽도 조각 이름 그대로 머리에 단 다른 객체의 값이 아니다.
        # Plan A answered not_found. After #638's ask-back: two starting candidates ask back (no value), one answers
        # with its name on line one, none stays not_found -- never another object's numbers under the piece.
        out, client = ask("esx08-holodeck 지난 24시간 CPU 사용률 추이")
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(client.read, [])
        out, client = ask("sc-fill 지난 7일 메모리 사용률 추이")
        self.assertEqual(client.read, ["vsc"], out)
        self.assertTrue(out["reply"].startswith("'sc-fill' 과 정확히 같은 이름은 없어 sc-fill01(VM) 의 값입니다.\n\nsc-fill01 "))
        out, client = ask("web-01 의 지난 7일 CPU 사용률 추이는?")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("closest:", out["detail"])
        self.assertEqual(client.read, [])

    def test_the_exact_vm_name_beside_a_kind_word_is_that_vm(self):
        out, client = ask("esx08-holodeck-911 VMkernel 지난 24시간 CPU 사용률 추이")
        self.assertEqual(client.read, ["v911"], out)
        self.assertTrue(text(out).startswith("esx08-holodeck-911 CPU 사용률"))

    def test_a_name_no_object_carries_is_still_not_found(self):
        out, client = ask("esx99 지난 24시간 CPU 사용률 추이")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertEqual(client.read, [])

    def test_a_cut_candidate_list_does_not_claim_the_name_is_nowhere(self):
        # 230 VMs whose names start with esx08 ahead of the host: the host is past the 200 rows read.
        crowd = [(f"vn{i}", f"esx08-nested-{i:03d}", "VirtualMachine", "VMWARE") for i in range(230)]
        out, client = ask("esx08 지난 24시간 CPU 사용률 추이", inventory=crowd + [INVENTORY[5]])
        # #638 되묻기 뒤: 읽은 200개가 모두 esx08 로 시작해 하나로 정하지 못한다 -- 읽은 것 안에서라고 밝히고 구체적인 이름을 묻는다.
        # After #638's ask-back: all 200 rows read start with esx08, so "type more", said to be among those read; no value.
        self.assertEqual(out.get("error"), "name_too_short", out)
        self.assertTrue(out["suggested_reply"].startswith("읽은 후보 200개(전체 231개) 안에서 'esx08' 을 하나로 정하지 못했습니다. "
                                                          "구체적인 객체 이름을 알려 주세요."), out["suggested_reply"])
        self.assertEqual(client.read, [])


class TestWhatStaysTheSame(unittest.TestCase):
    def test_a_vsan_datastore_latency_is_still_measured_on_its_vsan_cluster(self):
        out, client = ask("ks-mgmt-cl01-ds-vsan01 지난 7일 지연 추이")
        self.assertEqual(client.read, ["vsc1"], out)
        self.assertEqual(out["used"]["measured_on"], "vSAN Cluster(ks-mgmt-cl01)")
        self.assertIn("(측정 대상(measured on): vSAN Cluster(ks-mgmt-cl01))", text(out).split("\n")[0])

    def test_a_vsan_threshold_count_is_still_measured_on_its_vsan_cluster(self):
        out, client = ask("ks-mgmt-cl01-ds-vsan01 지연 10ms 초과 지난 7일 몇 번")
        self.assertEqual(client.read, ["vsc1"], out)
        self.assertIn("측정 대상(Measured on) vSAN Cluster(ks-mgmt-cl01)", text(out).split("\n")[0])

    def test_exact_names_answer_as_before(self):
        for q, rid in (("esx08.rainbow.lab 지난 24시간 CPU 사용률 추이", "h8"),
                       ("ks-mgmt-cl01 지난 24시간 메모리 사용률 추이", "cl1"),
                       ("sc-fill01 지난 7일 메모리 사용률 추이", "vsc")):
            with self.subTest(q=q):
                out, client = ask(q)
                self.assertEqual(client.read, [rid], out)
                self.assertFalse(out.get("error"), out)

    def test_the_chips_keep_the_asked_name(self):
        out, _ = ask("esx08 지난 24시간 CPU 사용률", name="esx08")
        self.assertTrue(any(c.startswith("esx08의 ") for c in out.get("next") or []), out.get("next"))


if __name__ == "__main__":
    unittest.main()
