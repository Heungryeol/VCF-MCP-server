"""#968 (B, 158 12-08): "우리 vcenter 인증서 만료일 알려줘" listed vCenter's VMCA CA three times -- "Root Certificate" twice
(the root of the TLS chain and of the STS chain) and "VMCA Root Certificate" once -- because Operations Fleet certificate
management records certificates per chain. The operator asked why there were two Root Certificates."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_slowdown import lab_service  # noqa: E402
from product_mcp.tools import _cert_kind, _fold_chain_roots  # noqa: E402

FQDN = "ks-vcs9-mgmt.rainbow.lab"
CA = "OU=VMware Engineering, O=ks-vcs9-mgmt.rainbow.lab, ST=California, C=US, DC=local, DC=vsphere, CN=CA"
DAY = 86_400_000
NOW = 1_796_000_000_000          # far enough ahead of the lab clock that every record is in the future


def rec(kind, to, by, days, group, role, pos, fqdn=FQDN, comp="vCenter", key=None):
    return {"applianceFqdn": fqdn, "displayApplianceType": comp, "categoryDisplayName": kind, "issuedTo": to,
            "issuedBy": by, "expiryDate": NOW + days * DAY, "daysToExpire": days, "displayStatus": "Active",
            "certificateResourceKey": key or f"{kind}:{group}:{pos}",
            "certificateMetadata": {"certificateChainGroupId": f"vc-1:{group}:default", "certificateChainRole": role,
                                    "certificateChainPosition": pos}}


def lab158():
    """The five vCenter records B read on 158 (getVcfCertificates, 12-08)."""
    return [rec("TLS Certificate", f"CN={FQDN}", CA, 648, "TLS_CERT", "LEAF", 0),
            rec("Root Certificate", CA, CA, 3565, "TLS_CERT", "ROOT", 1),
            rec("Root Certificate", CA, CA, 3565, "STS_CERT", "ROOT", 1),
            rec("STS Certificate", "CN=ssoserverSign", CA, 3565, "STS_CERT", "LEAF", 0),
            rec("VMCA Root Certificate", CA, CA, 3565, "VMCA_ROOT", "LEAF", 0)]


def ask(records, text="우리 vcenter 인증서 만료일 알려줘"):
    svc = lab_service()

    async def invoke(op_id, **kw):
        return {"ok": True, "data": {"vcfCertificateModels": [dict(r) for r in records]}}
    svc.invoke_api = invoke
    return asyncio.run(svc.query(text))


class TestTheSameRootIsOneRow(unittest.TestCase):
    def test_the_issues_five_records_are_three_rows_and_the_root_names_its_chains(self):
        out = ask(lab158())
        table = [line for line in out["reply"].splitlines() if FQDN in line]
        self.assertEqual(len(table), 3, out["reply"])
        self.assertTrue(any("VMCA Root Certificate (TLS·STS 체인의 루트)" in line for line in table), table)
        self.assertFalse(any("| Root Certificate |" in line for line in table), table)
        self.assertIn("전체 3개 -- 같은 루트 인증서를 체인마다 따로 적은 레코드 2개를 접음(원본 레코드 5개)",
                      out["reply"].splitlines()[0])

    def test_the_order_of_the_records_does_not_matter(self):
        out = ask(list(reversed(lab158())))
        table = [line for line in out["reply"].splitlines() if FQDN in line]
        self.assertEqual(len(table), 3, out["reply"])
        self.assertTrue(any("VMCA Root Certificate (STS·TLS 체인의 루트)" in line for line in table), table)

    def test_roots_with_no_leaf_of_their_ca_fold_into_one_root_row(self):
        records = [r for r in lab158() if r["categoryDisplayName"] != "VMCA Root Certificate"]
        table = [line for line in ask(records)["reply"].splitlines() if FQDN in line]
        self.assertEqual(len(table), 3)
        self.assertTrue(any("| Root Certificate (TLS·STS 체인의 루트) |" in line for line in table), table)

    def test_the_soonest_line_names_the_folded_row_too(self):
        soon = lab158()
        for r in soon:
            if r["issuedTo"] == CA:
                r["daysToExpire"] = 12
        out = ask(soon)
        self.assertIn("VMCA Root Certificate (TLS·STS 체인의 루트)", out["reply"])


class TestWhatIsNotTheSameIsNotFolded(unittest.TestCase):
    def test_a_root_of_another_ca_or_expiry_or_appliance_stays_its_own_row(self):
        records = lab158() + [
            rec("Root Certificate", "CN=Corp Root CA", "CN=Corp Root CA", 3000, "MACHINE_CERT", "ROOT", 1),
            rec("Root Certificate", CA, CA, 3564, "OTHER_CERT", "ROOT", 1),                 # one day apart
            rec("Root Certificate", CA, CA, 3565, "TLS_CERT", "ROOT", 1, fqdn="ks-vcs9-wld.rainbow.lab")]
        folded = _fold_chain_roots(records)
        self.assertEqual(len(folded), 6)
        # A root standing alone keeps main's text (review #974 P3-3).
        self.assertEqual(sorted(_cert_kind(c) for c in folded if c["categoryDisplayName"] == "Root Certificate"),
                         ["Root Certificate"] * 3)
        import copy
        before = copy.deepcopy(records)
        _fold_chain_roots(records)
        self.assertEqual(records, before)                              # the records read are not changed (P3-1)

    def test_the_record_count_is_that_of_the_rows_shown(self):
        # Review #974 P2-1: "30일 이내 1개" (the TLS leaf, nothing folded) carried "원본 레코드 5개".
        soon = lab158()
        soon[0]["daysToExpire"] = 20
        head = ask(soon)["reply"].splitlines()[0]
        self.assertIn("30일 이내 만료 인증서 1개 / 전체 1개", head)
        self.assertNotIn("원본 레코드", head)
        soon = lab158()
        for r in soon:
            if r["issuedTo"] == CA:
                r["daysToExpire"] = 12
        head = ask(soon)["reply"].splitlines()[0]
        self.assertIn("전체 1개 -- 같은 루트 인증서를 체인마다 따로 적은 레코드 2개를 접음(원본 레코드 3개)", head)

    def test_a_record_missing_a_key_or_with_no_chain_role_is_never_folded(self):
        no_issuer = lab158()
        no_issuer[2].pop("issuedBy")
        table = [line for line in ask(no_issuer)["reply"].splitlines() if FQDN in line]
        self.assertEqual(len(table), 4)
        plain = lab158()
        for r in plain:
            r.pop("certificateMetadata")                  # the 9.1 spec has no chain fields
        out = ask(plain)
        table = [line for line in out["reply"].splitlines() if FQDN in line]
        self.assertEqual(len(table), 5)
        self.assertNotIn("원본 레코드", out["reply"])

    def test_the_chain_fields_are_read_at_the_top_level_too(self):
        flat = lab158()
        for r in flat:
            r.update(r.pop("certificateMetadata"))
        self.assertEqual(len([l for l in ask(flat)["reply"].splitlines() if FQDN in l]), 3)


class TestARecordWithNoDayCount(unittest.TestCase):
    def test_the_cell_says_unknown_not_the_sort_value(self):
        # #1075 review P3-5: with no daysToExpire the sort value (10**9) was printed in the days column.
        records = lab158()
        records[0]["daysToExpire"] = None
        reply = ask(records)["reply"]
        self.assertNotIn("1000000000", reply)
        self.assertTrue(any(" | - | vCenter | " in line and "TLS Certificate" in line for line in reply.splitlines()), reply)


if __name__ == "__main__":
    unittest.main()
