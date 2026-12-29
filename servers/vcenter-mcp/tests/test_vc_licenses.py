"""Issue #46 (2026-10-21): "현재 라이선스 내역 알려줘" had no route on the
vCenter server -- the REST API has no licence list, and the model invented
"ask for vCenter 라이선스". vcenter_query now reads LicenseManager and
LicenseAssignmentManager: which sentences reach it, the licence table, the
per-host table, masked keys, and the failure and empty cases.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vc_licenses
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import vim_client                        # noqa: E402
from vcenter_mcp.tools import asks_vc_licenses, mask_license_key, wire_len   # noqa: E402

FULL_KEYS = ("AB0CD-1234E-56F7G-8H9J0-1AB2C", "ZY9XW-0J2AB-1C2D3-E4F5G-6H7J8")


def ask(svc, question, **kw):
    return asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw))


def table(out):
    data = out.get("data")
    return data.get("table", "") if isinstance(data, dict) else json.dumps(data, ensure_ascii=False)


class TestWhichSentences(unittest.TestCase):

    def test_licence_sentences(self):
        for q in ("vCenter 라이선스 알려줘", "현재 라이선스 내역 알려줘", "ESXi 호스트 라이선스 만료일",
                  "어떤 라이선스 쓰고 있어?", "esx11 라이선스", "라이센스 목록", "which licenses do we have?",
                  "vSphere license 만료일", "라이선스 등록 현황", "라이선스 할당 현황 보여줘"):
            self.assertTrue(asks_vc_licenses(q), q)

    def test_other_products_documents_and_alerts_stay(self):
        for q in ("NSX 라이선스 알려줘", "Operations 라이선스", "라이선스 할당 방법", "라이선스가 왜 할당이 안 돼?",
                  "라이선스 만료 알림 있어?", "License Is About To Expire 알람", "license-server01 CPU 사용률",
                  "nvidia-license-01 VM 상태", "Avi 라이선스", "라이선스 등록 오류",
                  "9.1 로 올린 뒤 vCenter 가 라이선스 서버에 연결이 안 돼", "VCF Operations 에서 라이선스 추가하는 방법",
                  "라이선스가 vCenter 에 할당이 안 되는데 왜 그래?", "vCenter 에 라이선스 키 등록"):
            self.assertFalse(asks_vc_licenses(q), q)

    def test_key_mask_is_the_operations_rule(self):
        self.assertEqual(mask_license_key("AB0CD-1234E-56F7G-8H9J0-1AB2C"), "AB0CD-1234E-56F7G-8H9J0-*****")
        self.assertEqual(mask_license_key("0123456789abcdef0123456789abcdef"), "0123456789abcdef01234567********")
        self.assertEqual(mask_license_key(""), "-")


class TestAnswers(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_licence_table(self):
        out = ask(self.svc, "현재 라이선스 내역 알려줘")
        self.assertEqual(out["used"]["query"], "vcenter_licenses")
        # The demo licences have fixed dates (demo_dryrun: 2026-12-15, 2027-03-31) and the count is against today: the
        # headline gains ", 30일 안 만료 1" from 30 days before and ", 만료됨 N" after. Both tests started failing on
        # 2026-11-15 without any code change and stopped every 159 deploy (update.sh runs these tests first).
        self.assertRegex(out["headline"], r"^vCenter 가 가진 라이선스 3개 — 평가판 1(?:, (?:30일 안 만료|만료됨) [12])*\.")
        self.assertIn("NSX·VCF Operations 라이선스는 이 목록에 없음", out["headline"])
        text = table(out)
        self.assertIn("AB0CD-1234E-56F7G-8H9J0-*****", text)
        self.assertIn("ESXi 3개 (esx08.rainbow.lab 외 2)", text)
        self.assertIn("vCenter ks-vcs9-mgmt.rainbow.lab", text)
        self.assertIn("96/128 cpuCore", text)
        self.assertIn("만료일 정보 없음(vCenter 가 주지 않음)", text)   # not "없음" (review M3)
        dump = json.dumps(out, ensure_ascii=False)
        for key in FULL_KEYS:
            self.assertNotIn(key, dump)

    def test_hosts_and_a_named_host(self):
        out = ask(self.svc, "ESXi 호스트 라이선스 만료일")
        self.assertTrue(out["headline"].startswith("ESXi 호스트에 할당된 라이선스 4건"), out["headline"])
        text = table(out)
        self.assertNotIn("ks-vcs9-mgmt", text)
        self.assertNotIn("| kind |", text)
        hosts = [line.split("|")[1].strip() for line in text.splitlines()[2:]]
        self.assertEqual(hosts, sorted(hosts))
        out = ask(self.svc, "esx11 라이선스")
        self.assertTrue(out["headline"].startswith("esx11 에 할당된 라이선스 1건"), out["headline"])
        self.assertIn("Evaluation Mode", table(out))
        # A host's evaluation is its own period, not vCenter's (QA on #51 M3).
        self.assertIn("만료일 모름(평가판, 호스트마다 다름)", table(out))

    def test_read_failure_is_said(self):
        async def broken():
            raise RuntimeError("session gone")
        self.svc.vim.collect_licenses = broken
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertEqual(out.get("error"), "license_read_failed")
        self.assertIn("조회에 실패", out["suggested_reply"])

    def test_assignment_failure_in_host_view(self):
        real = self.svc.vim.collect_licenses

        async def no_assignments():
            got = await real()
            return dict(got, assigned=[], errors=["assignments: InvalidState"])
        self.svc.vim.collect_licenses = no_assignments
        out = ask(self.svc, "ESXi 호스트 라이선스 만료일")
        self.assertEqual(out.get("error"), "license_assignments_failed")
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertIn("할당 대상 조회 실패", out["headline"])
        self.assertIn("조회 실패", table(out))

    def test_evaluation_only_drops_empty_columns(self):
        real = self.svc.vim.collect_licenses

        async def evaluation_only():
            got = await real()
            lic = [x for x in got["licenses"] if x["evaluation"]]
            return dict(got, licenses=lic, assigned=[dict(a, key=lic[0]["key"]) for a in got["assigned"]])
        self.svc.vim.collect_licenses = evaluation_only
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertRegex(out["headline"], r"^vCenter 가 가진 라이선스 1개 — 평가판 1(?:, (?:30일 안 만료|만료됨) [12])*\.")
        text = table(out)
        self.assertNotIn("| product |", text)
        self.assertNotIn("| used |", text)
        self.assertIn("| edition |", text)
        self.assertIn("ESXi 4개 (esx08.rainbow.lab 외 3)", text)

    def test_no_licence(self):
        async def none():
            return {"licenses": [], "assigned": [], "errors": []}
        self.svc.vim.collect_licenses = none
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertIn("라이선스가 없습니다", out["headline"])
        self.assertEqual(out["data"], [])

    def test_fits_the_small_cap(self):
        svc = demo_dryrun.build(1000)
        for q in ("현재 라이선스 내역 알려줘", "ESXi 호스트 라이선스 만료일"):
            out = ask(svc, q)
            self.assertLessEqual(wire_len(out), 1000, q)
            for key in FULL_KEYS:
                self.assertNotIn(key, json.dumps(out, ensure_ascii=False), q)


class TestSdkRead(unittest.TestCase):
    """_licenses_blocking over pyVmomi-shaped objects."""

    def _si(self, assignments):
        kv = lambda k, v: types.SimpleNamespace(key=k, value=v)       # noqa: E731
        evaluation = types.SimpleNamespace(properties=[kv("expirationDate", dt.datetime(2026, 12, 15, 1, 0))])
        lic = [types.SimpleNamespace(licenseKey="00000-00000-00000-00000-00000", editionKey="eval",
                                     name="Evaluation Mode", total=0, used=None, costUnit="", properties=[]),
               types.SimpleNamespace(licenseKey="AB0CD-1234E-56F7G-8H9J0-1AB2C", editionKey="esx.vcf.cpuCore",
                                     name="VMware vSphere 9 Enterprise Plus", total=128, used=96, costUnit="cpuCore",
                                     properties=[kv("ProductName", "VMware ESX Server"), kv("ProductVersion", "9.0")])]
        lm = types.SimpleNamespace(evaluation=evaluation, licenses=lic,
                                   licenseAssignmentManager=types.SimpleNamespace(QueryAssignedLicenses=assignments))
        content = types.SimpleNamespace(licenseManager=lm)
        return types.SimpleNamespace(RetrieveContent=lambda: content)

    def test_read(self):
        item = types.SimpleNamespace(entityDisplayName="esx08.rainbow.lab", entityId="host-10",
                                     assignedLicense=types.SimpleNamespace(licenseKey="AB0CD-1234E-56F7G-8H9J0-1AB2C",
                                                                           name="VMware vSphere 9 Enterprise Plus"),
                                     properties=[types.SimpleNamespace(key="ProductName", value="VMware ESX Server")])
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        got = client._licenses_blocking(self._si(lambda: [item]))
        self.assertEqual(got["errors"], [])
        evaluation, esx = got["licenses"]
        self.assertTrue(evaluation["evaluation"])
        self.assertEqual(evaluation["expires"], "2026-12-15")          # from the evaluation block, KST day
        self.assertEqual(esx["product"], "VMware ESX Server")
        self.assertEqual(esx["expires"], "")
        self.assertEqual(got["assigned"][0]["entity"], "esx08.rainbow.lab")

    def test_assignment_read_fails(self):
        def boom():
            raise RuntimeError("no privilege")
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        got = client._licenses_blocking(self._si(boom))
        self.assertEqual(len(got["licenses"]), 2)
        self.assertEqual(got["assigned"], [])
        self.assertEqual(got["errors"], ["assignments: RuntimeError"])


class TestQaOn51(unittest.TestCase):
    """Admin QA on #51 (2026-10-22)."""

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_h1_product_word_as_name_is_the_list(self):
        out = ask(self.svc, "vCenter 라이선스 알려줘", name="vCenter")
        self.assertTrue(out["headline"].startswith("vCenter 가 가진 라이선스 3개"), out["headline"])
        out = ask(self.svc, "라이선스 보여줘", name="ESXi")
        self.assertTrue(out["headline"].startswith("ESXi 호스트에 할당된 라이선스 4건"), out["headline"])

    def test_h1_unknown_name_is_not_no_licence(self):
        out = ask(self.svc, "esx1 라이선스")
        self.assertIn("'esx1' 이라는 이름의 객체가 vCenter 라이선스 할당 목록에 없습니다", out["headline"])
        self.assertNotIn("할당된 라이선스가", out["headline"])

    def test_m1_spaced_values_are_not_keys(self):
        from vcenter_mcp.tools import license_field_mask, shown_license_value
        self.assertIsNone(license_field_mask("Evaluation Mode"))
        self.assertIsNone(license_field_mask("VMware Cloud Foundation 9 Enterprise"))
        self.assertEqual(shown_license_value("SHORT"), "SHORT")
        self.assertEqual(shown_license_value(FULL_KEYS[0]), "AB0CD-1234E-56F7G-8H9J0-*****")
        self.assertEqual(shown_license_value("VCF-ENTERPRISE-PLUS-X"), "VCF-ENTERPRISE-PLUS-*")
        self.assertEqual(shown_license_value("name AB0CD-1234E-56F7G-8H9J0-1AB2C"),
                         "name AB0CD-1234E-56F7G-8H9J0-*****")                 # L1: a key inside a name
        self.assertIn("| Evaluation Mode |", table(ask(self.svc, "esx11 라이선스")))

    def test_m2_nsx_licence_goes_to_nsx_query(self):
        out = ask(self.svc, "NSX 라이선스 언제 만료돼?")
        self.assertEqual((out.get("redirect"), out.get("other_tool")), ("other_tool", "nsx_query"))
        for q in ("NSX 라이선스 알림", "NSX 라이선스 등록 방법"):
            self.assertFalse(asks_vc_licenses(q), q)

    def test_m3_evaluation_without_a_date(self):
        real = self.svc.vim.collect_licenses

        async def undated():
            got = await real()
            return dict(got, licenses=[dict(x, expires="") if x["evaluation"] else x for x in got["licenses"]])
        self.svc.vim.collect_licenses = undated
        self.assertIn("만료일 모름(평가판)", table(ask(self.svc, "vCenter 라이선스 알려줘")))

    def test_m3_hours_left_give_the_day(self):
        si = TestSdkRead()._si(lambda: [])
        si.RetrieveContent().licenseManager.evaluation = types.SimpleNamespace(
            properties=[types.SimpleNamespace(key="expirationHours", value=48)])
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        got = client._licenses_blocking(si)
        self.assertRegex(got["licenses"][0]["expires"], r"^\d{4}-\d{2}-\d{2}$")

    def test_m4_unused_evaluation_counted_apart(self):
        real = self.svc.vim.collect_licenses

        async def unused():
            got = await real()
            return dict(got, assigned=[a for a in got["assigned"] if not a["key"].startswith("00000")])
        self.svc.vim.collect_licenses = unused
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertIn("평가판 1(할당 0)", out["headline"])

    def test_m5_status_and_unassigned_hosts(self):
        out = ask(self.svc, "vCenter 라이선스 상태 어떻게 돼?")
        self.assertEqual(out["used"]["query"], "vcenter_licenses")
        out = ask(self.svc, "라이선스 할당 안 된 호스트 있어?")
        self.assertTrue(out["headline"].startswith("ESXi 호스트에 평가판(정식 라이선스 미할당)으로 도는 것 1건"),
                        out["headline"])
        self.assertIn("esx11", table(out))
        self.assertNotIn("esx08", table(out))
        self.assertFalse(asks_vc_licenses("라이선스가 vCenter 에 할당이 안 되는데 왜 그래?"))

    def test_l2_expiry_counts_said_when_zero(self):
        out = ask(self.svc, "ESXi 호스트 라이선스 만료일")
        self.assertIn("30일 안 만료 0, 만료됨 0", out["headline"])

    def test_l3_named_objects_narrow_the_table(self):
        out = ask(self.svc, "esx08,esx09 라이선스")
        text = table(out)
        self.assertIn("esx08", text)
        self.assertIn("esx09", text)
        self.assertNotIn("esx10", text)
        out = ask(self.svc, "평가판 라이선스 쓰는 호스트")
        self.assertIn("esx11", table(out))
        self.assertNotIn("esx08", table(out))


class TestReviewOn51(unittest.TestCase):
    """Admin review on #51 (2026-10-23 13:21 KST)."""

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_h1_conditions_results_and_how_to_are_documents(self):
        for q in ("라이선스 만료되면 어떻게 돼?", "라이선스 갱신하려면?", "vCenter 라이선스 바꾸는 법",
                  "VCF 9 라이선스 모델 설명해줘", "esx08 에 라이선스 할당하는 방법", "평가판 기간 연장 방법"):
            with self.subTest(q=q):
                self.assertFalse(asks_vc_licenses(q))
                self.assertNotEqual((ask(self.svc, q).get("used") or {}).get("query"), "vcenter_licenses")
        # A status question keeps its "어떻게 돼"; a renewal date is a date.
        for q in ("vCenter 라이선스 상태 어떻게 돼?", "라이선스 갱신일 알려줘"):
            self.assertTrue(asks_vc_licenses(q), q)

    def test_h2_vgpu_and_nvidia_licences_are_not_licence_manager(self):
        for q in ("vGPU 라이선스 확인", "NVIDIA vGPU license 상태", "DLS 라이선스 서버 상태", "엔비디아 라이선스"):
            self.assertFalse(asks_vc_licenses(q), q)

    def test_m1_change_requests_say_read_only_first(self):
        for q in ("esx08 에 라이선스 할당해줘", "라이선스 키 변경해줘", "라이선스 삭제해줘", "esx08 라이선스 할당 해제해줘"):
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertEqual(out["used"]["query"], "vcenter_licenses")
                self.assertTrue(out["headline"].startswith("이 서버는 읽기 전용이라 라이선스를 할당·변경·삭제하지 않습니다"),
                                out["headline"])
        self.assertIn("현재 상태: esx08 에 할당된 라이선스 1건", ask(self.svc, "esx08 에 라이선스 할당해줘")["headline"])
        # A plain question carries no notice; "할당하지 않은" is not a request.
        self.assertNotIn("읽기 전용", ask(self.svc, "vCenter 라이선스 알려줘")["headline"])
        self.assertNotIn("읽기 전용", ask(self.svc, "라이선스 할당하지 않은 호스트")["headline"])

    def _many(self, n=61):
        real = self.svc.vim.collect_licenses

        async def many():
            got = await real()
            base = dt.date.today()
            lic = [{"key": f"AAAAA-BBBBB-CCCCC-DDDDD-{i:05d}", "name": f"VMware vSphere 9 Enterprise Plus #{i}",
                    "product": "VMware ESX Server", "version": "9.0", "edition": "esx.vcf.cpuCore",
                    "expires": (base + dt.timedelta(days=200 - 3 * i)).isoformat(), "total": 16, "used": 8,
                    "unit": "cpuCore", "evaluation": False} for i in range(n)]
            return dict(got, licenses=lic, assigned=[])
        self.svc.vim.collect_licenses = many

    def test_m2_a_cut_table_says_how_many_it_shows_and_expiry_sorts_nearest_first(self):
        self._many()
        out = ask(self.svc, "vCenter 라이선스 만료일 알려줘")
        self.assertTrue(out.get("truncated"), out["headline"])
        self.assertRegex(out["headline"], r"표에는 그중 \d+개\.$")
        self.assertIn("vCenter 가 가진 라이선스 61개", out["headline"])
        rows = [ln for ln in table(out).splitlines() if ln.startswith("| VMware")]
        self.assertIn("#60", rows[0])                     # 200 - 180 = 20 days, the nearest
        self.assertLessEqual(wire_len(out), 2800)

    def test_m3_undated_points_to_operations(self):
        out = ask(self.svc, "vCenter 라이선스 알려줘")
        self.assertIn("만료일이 없는 라이선스는 VCF Operations 라이선스에서 확인.", out["headline"])

    def test_m4_evaluation_without_the_licence_word(self):
        for q in ("평가판으로 도는 호스트 있어?", "esx11 평가판이야?"):
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertEqual(out["used"]["query"], "vcenter_licenses")
                self.assertIn("esx11", table(out))
                self.assertNotIn("esx08", table(out))

    def test_l1_the_key_column_is_always_masked(self):
        from vcenter_mcp.tools import shown_license_key
        self.assertEqual(shown_license_key("ABCDE-12345"), "ABCDE-*****")
        self.assertEqual(shown_license_key("abcd1234"), "********")
        self.assertEqual(shown_license_key(FULL_KEYS[0]), "AB0CD-1234E-56F7G-8H9J0-*****")

    def test_l2_an_empty_key_is_no_evaluation(self):
        si = TestSdkRead()._si(lambda: [])
        lm = si.RetrieveContent().licenseManager
        lm.licenses = [types.SimpleNamespace(licenseKey="", name="Unnamed", editionKey="", total=0, used=0,
                                             costUnit="", properties=[])]
        client = vim_client.VimClient.__new__(vim_client.VimClient)
        got = client._licenses_blocking(si)
        self.assertFalse(got["licenses"][0]["evaluation"])

    def test_l3_over_use_reads_the_list(self):
        real = self.svc.vim.collect_licenses

        async def over():
            got = await real()
            return dict(got, licenses=[dict(x, used=140) if x.get("total") == 128 else x for x in got["licenses"]])
        self.svc.vim.collect_licenses = over
        out = ask(self.svc, "라이선스 초과 사용 호스트 있어?")
        self.assertIn("총량을 넘게 쓰는 라이선스 1", out["headline"])
        self.assertIn("140/128 cpuCore", table(out))

    def test_l4_seoul_without_tzdata_is_still_kst(self):
        from unittest import mock
        with mock.patch.object(vim_client, "ZoneInfo", side_effect=Exception("no tzdata")):
            self.assertEqual(vim_client._local_tz().utcoffset(None), dt.timedelta(hours=9))



class TestTheDayItRunsOut(unittest.TestCase):
    """2026-12-15: the lab's evaluation licence ran out that day and the row said "0일 남음"."""

    def test_today_is_said_as_today(self):
        import datetime as dt
        from vcenter_mcp.tools import _license_expiry
        today = dt.date(2026, 12, 15)
        self.assertEqual(_license_expiry("2026-12-15", today), ("2026-12-15 (오늘 만료)", 0))
        self.assertEqual(_license_expiry("2026-12-16", today), ("2026-12-16 (1일 남음)", 1))
        self.assertEqual(_license_expiry("2026-12-14", today), ("2026-12-14 (만료됨, 1일 지남)", -1))

if __name__ == "__main__":
    unittest.main()
