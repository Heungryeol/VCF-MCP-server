"""Offline tests for infra_setup.py (brcm-setup infra): temp env files, scripted answers, a fake SDDC
Manager and fake vCenters behind httpx.MockTransport -- no network.

    cd deploy/photon && python3 -m unittest test_infra_setup -v

What they hold: the keys each of the four types writes, primary vs. additional, the legacy place numbers
the gateway's own FleetConfig reads back (empty places keep their number), duplicates and refused hosts
change nothing, --dry-run writes nothing and touches no network, the file keeps its mode and owner, remove
keeps the other places' numbers and never leaves the legacy vCenters without VC_HOST -- and that no
password appears in any stdout, stderr or log line of any of it. Review #706 findings are named R706-<n>
(round 1) and R706r2-<n> (round 2).

The admin's decision of 2026-11-17 (PR #706 comment 6922327486) is held here too: the primary VCF is the
newest VCF -- a newer one takes its place only after it is shown and confirmed, VCF with VCF only -- and
the wizard no longer moves a primary into a legacy place or raises a legacy to primary: it changes
nothing and says how (TestNewestVcf, TestNoMoveNoPromote).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from typing import Dict, List, Optional
from unittest import mock
from urllib.parse import quote, quote_plus

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx  # noqa: E402

import infra_setup as wiz  # noqa: E402
from brcm_mcp import fleet  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "brcm-mcp.env.template")
SETUP = os.path.join(HERE, "..", "ova", "guest", "brcm-setup")

# Every password these tests hand the wizard or put in a file: none may show anywhere.
SECRETS = {
    "OPS_PW": "Ops-secret-1#",
    "SDDC_PW": "Sddc secret $HOME 2",
    "SSO_PW": "Sso'quote\"dbl\\back`tick",
    "VC_PW": "Vc-p@ss:w0rd!",
    "VC2_PW": "second-vcenter-pw",
    "NSX_PW": "Nsx-only-secret-9",
    "OLD_PW": "Old-primary-pw-7",
    "URL_PW": "Hidden!Url#Pw",
    "AVI_PW": "Avi'pw $HOME #1",
    "NI_PW": "Ni \"pw\" `x` 2",
}
MGMT = {"sddc-a.lab": "vc-m01.lab", "sddc-b.lab": "vc-b01.lab"}


class Lab:
    """SDDC Manager sddc-*.lab and vCenters *.lab. Records every request (method, host, path)."""

    def __init__(self, vc_versions: Optional[Dict[str, str]] = None, sddc_login: int = 200,
                 nsx: bool = True, sddc_version: str = "9.0.1.0-24962180", raise_with: str = "",
                 rest: bool = False, mgmt: Optional[Dict[str, str]] = None,
                 sddc_versions: Optional[Dict[str, str]] = None, sddc_reject=(),
                 mgmt_versions: Optional[Dict[str, str]] = None):
        self.vc_versions = vc_versions or {}
        self.sddc_login = sddc_login
        self.nsx = nsx
        self.sddc_version = sddc_version
        self.raise_with = raise_with
        self.rest = rest
        self.mgmt = dict(MGMT, **(mgmt or {}))
        self.sddc_versions = sddc_versions or {}      # per SDDC Manager, else sddc_version
        self.sddc_reject = tuple(sddc_reject)          # SDDC Managers whose admin account differs: 401
        self.mgmt_versions = mgmt_versions or {}      # per SDDC Manager: its management vCenter's version
        self.seen: List[tuple] = []
        self.logins: List[tuple] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.seen.append((request.method, host, path))
        if self.raise_with:
            # A client library that puts the login in its error text, plain and URL-encoded: the wizard
            # must mask both.
            raise httpx.ConnectError(f"cannot reach https://user:{quote(self.raise_with, safe='')}@{host}/ "
                                     f"({self.raise_with})", request=request)
        if host.startswith("sddc"):
            return self.sddc(request, host, path)
        return self.vcenter(request, host, path)

    def sddc(self, request, host, path):
        if path == "/v1/tokens":
            body = json.loads(request.content)
            self.logins.append((body["username"], body["password"]))
            if host in self.sddc_reject:
                return httpx.Response(401, json={"message": "bad"})
            if self.sddc_login != 200:
                return httpx.Response(self.sddc_login, json={"message": "bad"})
            return httpx.Response(200, json={"accessToken": "tok"})
        if request.headers.get("authorization") != "Bearer tok":
            return httpx.Response(401)
        mgmt = self.mgmt.get(host, f"vc-{host.split('.')[0]}.lab")
        if path == "/v1/domains":
            return httpx.Response(200, json={"elements": [{"id": "d2", "name": "w01", "type": "VI"},
                                                          {"id": "d1", "name": "m01", "type": "MANAGEMENT"}]})
        if path == "/v1/vcenters":
            return httpx.Response(200, json={"elements": [
                {"id": "v2", "fqdn": "vc-w01.lab", "domain": {"id": "d2"}},
                {"id": "v1", "fqdn": mgmt, "domain": {"id": "d1"}, "version": self.mgmt_versions.get(host, "")}]})
        if path == "/v1/nsxt-clusters":
            rows = [{"id": "n1", "vipFqdn": "nsx-m01.lab", "domains": [{"id": "d1"}]}] if self.nsx else []
            return httpx.Response(200, json={"elements": rows})
        if path == "/v1/sddc-managers":
            return httpx.Response(200, json={"elements": [{"id": "s1", "version": self.sddc_versions.get(host, self.sddc_version)}]})
        # /v1/credentials hands out every password SDDC Manager keeps: the wizard must not ask.
        return httpx.Response(500)

    def vcenter(self, request, host, path):
        auth = request.headers.get("authorization", "")
        if self.rest:
            if path == "/api/session":
                return httpx.Response(404)
            if path == "/rest/com/vmware/cis/session" and request.method == "POST":
                self.logins.append(tuple(base64.b64decode(auth.split()[1]).decode().split(":", 1)))
                return httpx.Response(200, json={"value": "rest-token"})
            if path == "/rest/com/vmware/cis/session" and request.method == "DELETE":
                return httpx.Response(200)
            if path == "/rest/appliance/system/version":
                if request.headers.get("vmware-api-session-id") != "rest-token":
                    return httpx.Response(401)
                return httpx.Response(200, json={"value": {"version": self.vc_versions.get(host, "7.0.1.00000")}})
            return httpx.Response(404)
        if path == "/api/session" and request.method == "POST":
            self.logins.append(tuple(base64.b64decode(auth.split()[1]).decode().split(":", 1)))
            return httpx.Response(201, json="vc-token")
        if path == "/api/session" and request.method == "DELETE":
            return httpx.Response(204)
        if path == "/api/appliance/system/version":
            if request.headers.get("vmware-api-session-id") != "vc-token":
                return httpx.Response(401)
            return httpx.Response(200, json={"version": self.vc_versions.get(host, "8.0.3.00400"), "build": "1"})
        return httpx.Response(404)


class Script:
    """Scripted answers: `ask` pops from texts, `secret` from passwords; both record the prompts.
    An exhausted script raises EOFError, as input() does at the end of stdin."""

    def __init__(self, texts=(), passwords=()):
        self.texts, self.passwords = list(texts), list(passwords)
        self.asked, self.hidden = [], []
        self.out: Optional[io.StringIO] = None
        self.screens: List[str] = []          # what was on the screen when each question came

    def ask(self, prompt):
        self.asked.append(prompt)
        self.screens.append(self.out.getvalue() if self.out else "")
        if not self.texts:
            raise EOFError
        return self.texts.pop(0)

    def secret(self, prompt):
        self.hidden.append(prompt)
        if not self.passwords:
            raise EOFError
        return self.passwords.pop(0)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="infra-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.env = os.path.join(self.dir, "brcm-mcp.env")
        shutil.copy(TEMPLATE, self.env)
        os.chmod(self.env, 0o640)
        patcher = mock.patch.dict(os.environ, SECRETS)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.outputs: List[str] = []

    def run_wiz(self, *argv, lab=None, script=None, interactive=False):
        out, err = io.StringIO(), io.StringIO()
        handler = logging.Handler()
        records: List[str] = []
        handler.emit = lambda r: records.append(r.getMessage())
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        script = script or Script()
        script.out = out
        self.lab = lab or Lab()
        try:
            rc = wiz.main(["--env", self.env, *argv], transport=httpx.MockTransport(self.lab),
                          io=wiz.IO(ask=script.ask, secret=script.secret, out=out, err=err,
                                    interactive=interactive))
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        text = out.getvalue() + err.getvalue() + "\n".join(records) + "\n".join(script.asked + script.hidden)
        self.outputs.append(text)
        self.assertNoSecret(text)
        self.assertNotIn("Traceback", text)
        return rc, out.getvalue(), err.getvalue()

    def assertNoSecret(self, text):
        for value in SECRETS.values():
            for form in {value, quote(value, safe=""), quote_plus(value), quote(value, safe="!$&'()*+,;=")}:
                self.assertNotIn(form, text)

    def values(self) -> Dict[str, str]:
        out = {}
        env = wiz.EnvFile(self.env)
        for key in env.keys():
            out[key] = env.current(key)
        return out

    def raw(self) -> bytes:
        with open(self.env, "rb") as handle:
            return handle.read()

    @contextmanager
    def gateway_env(self):
        """The env file as the gateway's own loader reads it, in os.environ for the fleet code."""
        with mock.patch.dict(os.environ, {}, clear=True):
            from brcm_mcp.server import load_env_file
            load_env_file(self.env)
            yield

    def seed(self, **values):
        env = wiz.EnvFile(self.env)
        for k, v in values.items():
            env.set(k, v)
        env.save()

    def append(self, text):
        with open(self.env, "a", encoding="utf-8") as handle:
            handle.write(text)


def vs(kind, host, pw="VC_PW", user="ro@vsphere.local", *more):
    return ("add", "--type", kind, "--vc-host", host, "--vc-user", user, "--vc-password-env", pw, "--no-verify", *more)


VCF9 = ("add", "--type", "1", "--ops-host", "ops.lab", "--ops-user", "ops-ro", "--ops-password-env", "OPS_PW",
        "--sddc-host", "sddc-a.lab", "--sddc-user", "admin@local", "--sddc-password-env", "SDDC_PW",
        "--sso-user", "ro@vsphere.local", "--sso-password-env", "SSO_PW")
SECOND = ("add", "--type", "2", "--sddc-host", "sddc-b.lab", "--sddc-user", "fleet-admin@local",
          "--sddc-password-env", "SDDC_PW")


# ---------------------------------------------------------------- vSphere
class TestVsphere(Base):
    def test_first_vsphere_becomes_the_primary_with_vcenter_tools_only(self):
        lab = Lab(vc_versions={"vc8.lab": "8.0.3.00400"})
        rc, out, err = self.run_wiz(*vs("3", "vc8.lab")[:-1], lab=lab)
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["VC_PASSWORD"]), ("vc8.lab", "ro@vsphere.local", SECRETS["VC_PW"]))
        self.assertEqual((v["BRCM_PRIMARY_PLATFORM"], v["BRCM_PRIMARY_VERSION"]), ("legacy", "vsphere-8.0"))
        self.assertEqual((v["OPS_HOST"], v["NSX_HOST"], v["LOGS_HOST"]), ("", "", ""))
        self.assertNotIn("FLEET_LEGACY_VCENTERS", v)
        self.assertIn("vSphere 8.0 와 맞습니다", out)
        self.assertIn("VC_PASSWORD: (비어 있음) -> (설정됨, 13자)", out)
        self.assertEqual(lab.logins, [("ro@vsphere.local", SECRETS["VC_PW"])])
        self.assertIn(("DELETE", "vc8.lab", "/api/session"), lab.seen)
        with self.gateway_env():
            self.assertEqual(os.environ["VC_PASSWORD"], SECRETS["VC_PW"])

    def test_a_url_is_kept_as_its_host(self):
        rc, out, _ = self.run_wiz(*vs("3", "https://vc8.lab:443/ui"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.values()["VC_HOST"], "vc8.lab")
        self.assertIn("호스트만 씁니다: vc8.lab", out)

    def test_a_second_vsphere_is_a_legacy_place_with_its_own_account_and_version(self):
        self.run_wiz(*vs("3", "vc8.lab"))
        lab = Lab(vc_versions={"vc7.lab": "8.0.3.00400"})
        rc, out, err = self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7@vsphere.local")[:-1], lab=lab)
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual(v["FLEET_LEGACY_VCENTERS"], "vc7.lab")
        self.assertEqual((v["FLEET_LEGACY_1_USER"], v["FLEET_LEGACY_1_PASSWORD"], v["FLEET_LEGACY_1_VERSION"]),
                         ("ro7@vsphere.local", SECRETS["VC2_PW"], "vsphere-7.0"))
        self.assertEqual(v["VC_HOST"], "vc8.lab")
        self.assertIn("버전은 8.0.3.00400 인데 선택한 종류는 vSphere 7.0", err)
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual(cfg.legacy, ["vc7.lab"])
            self.assertEqual(cfg.legacy_account(0).source, "FLEET_LEGACY_1_*")

    def test_empty_places_keep_their_numbers(self):
        self.seed(VC_HOST="vc8.lab", VC_USER="ro", VC_PASSWORD="x" * 8, BRCM_PRIMARY_PLATFORM="legacy",
                  FLEET_LEGACY_VCENTERS="a.lab,,b.lab,", FLEET_LEGACY_3_USER="b-user", FLEET_LEGACY_3_PASSWORD="b" * 9,
                  FLEET_LEGACY_1_USER="a-user", FLEET_LEGACY_1_PASSWORD="a" * 9)
        rc, out, _ = self.run_wiz(*vs("4", "c.lab", "VC2_PW", "c-user"))
        self.assertEqual(rc, 0)
        self.assertIn("자리 4", out)
        self.assertEqual(self.values()["FLEET_LEGACY_VCENTERS"], "a.lab,,b.lab,c.lab")
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual(cfg.legacy_places, [1, 3, 4])
            self.assertEqual([cfg.legacy_account(i).user for i in range(3)], ["a-user", "b-user", "c-user"])
            self.assertEqual(cfg.legacy_account(2).password, SECRETS["VC2_PW"])
            self.assertEqual(cfg.legacy_stray + cfg.legacy_empty, [])

    def test_the_same_host_twice_changes_nothing(self):
        self.run_wiz(*vs("3", "vc8.lab"))
        before = self.raw()
        for host in ("vc8.lab", "VC8", "https://vc8.lab/"):
            rc, out, _ = self.run_wiz(*vs("4", host, "VC2_PW", "x"))
            self.assertEqual(rc, 0)
            self.assertIn("이미 등록되어 있습니다", out)
        self.assertEqual(self.raw(), before)

    def test_a_host_with_a_login_space_or_semicolon_is_refused_unrepeated(self):
        before = self.raw()
        for bad in (f"https://admin:{SECRETS['VC_PW']}@vc.lab/", "vc a.lab", "a.lab;b.lab", f"x@{SECRETS['NSX_PW']}"):
            rc, out, err = self.run_wiz(*vs("3", bad))
            self.assertEqual(rc, 1)
            self.assertIn("호스트 이름(또는 IP)만", err)
            self.assertNotIn(bad, out + err)
        self.assertEqual(self.raw(), before)

    def test_dry_run_writes_nothing_and_shows_secrets_as_length(self):
        before = self.raw()
        rc, out, _ = self.run_wiz(*vs("3", "vc8.lab"), "--dry-run")
        self.assertEqual(rc, 0)
        self.assertEqual(self.raw(), before)
        self.assertIn("바뀔 키 6개", out)
        self.assertIn("VC_HOST: (비어 있음) -> vc8.lab", out)
        self.assertIn(f"(설정됨, {len(SECRETS['VC_PW'])}자)", out)
        self.assertIn("쓰지 않았습니다", out)

    def test_the_minor_release_counts(self):
        # Chose 3 (vSphere 8.0); a vCenter 8.1 is not that (mutation M08: the minor was ignored).
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab")[:-1], lab=Lab(vc_versions={"vc8.lab": "8.1.0.00100"}))
        self.assertEqual(rc, 0)
        self.assertIn("선택한 종류는 vSphere 8.0(vCenter 8.0)", err)

    def test_an_older_vcenter_7_is_read_through_rest(self):
        # 7.0 before U2 has no /api: the version comes from /rest (mutation M09: no fallback).
        lab = Lab(rest=True, vc_versions={"vc7.lab": "7.0.1.00000"})
        rc, out, err = self.run_wiz(*vs("4", "vc7.lab")[:-1], lab=lab)
        self.assertEqual(rc, 0, err)
        self.assertIn("vSphere 7.0 와 맞습니다", out)
        self.assertIn(("DELETE", "vc7.lab", "/rest/com/vmware/cis/session"), lab.seen)


# ---------------------------------------------------------------- VCF
class TestVcf(Base):
    def test_vcf9_primary_uses_the_sso_account_and_keeps_its_sddc_manager_out_of_the_fleet(self):
        lab = Lab(vc_versions={"vc-m01.lab": "9.0.1.0"})
        rc, out, err = self.run_wiz(*VCF9, lab=lab)
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["OPS_HOST"], v["OPS_USER"], v["OPS_PASSWORD"]), ("ops.lab", "ops-ro", SECRETS["OPS_PW"]))
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["VC_PASSWORD"]), ("vc-m01.lab", "ro@vsphere.local", SECRETS["SSO_PW"]))
        self.assertEqual((v["NSX_HOST"], v["NSX_USER"], v["NSX_PASSWORD"]), ("nsx-m01.lab", "ro@vsphere.local", SECRETS["SSO_PW"]))
        self.assertEqual((v["BRCM_PRIMARY_PLATFORM"], v["BRCM_PRIMARY_VERSION"], v["BRCM_PRIMARY_SDDC"], v["LOGS_HOST"]),
                         ("vcf", "vcf-9", "sddc-a.lab", "auto"))
        # Not a fleet member: the gateway would read the admin-grade accounts at every start. Nor is the
        # SDDC account kept: it was for discovery only.
        self.assertNotIn("FLEET_SDDC_MANAGERS", v)
        self.assertNotIn("FLEET_SDDC_USER", v)
        self.assertNotIn("FLEET_SDDC_PASSWORD", v)
        self.assertIn("저장하지 않습니다", out)
        self.assertIn("VCF 9.x 와 맞습니다", out)
        self.assertFalse([s for s in lab.seen if s[2] == "/v1/credentials"])
        with self.gateway_env():
            self.assertEqual(os.environ["VC_PASSWORD"], SECRETS["SSO_PW"])
            self.assertFalse(fleet.FleetConfig.from_env().enabled)

    def test_vcf9_with_a_vcenter_8_says_the_type_does_not_match(self):
        rc, _, err = self.run_wiz(*VCF9, lab=Lab(vc_versions={"vc-m01.lab": "8.0.3.00400"}, sddc_version="5.2.1.0-1"))
        self.assertEqual(rc, 0)
        self.assertIn("SDDC Manager 버전 5.2.1.0-1", err)
        self.assertIn("선택한 종류는 VCF 9.x(vCenter 9.x)", err)

    def test_failed_discovery_is_said_and_the_vcenter_is_asked_by_hand(self):
        rc, _, err = self.run_wiz(*VCF9, lab=Lab(sddc_login=401))
        self.assertEqual(rc, 1)
        self.assertIn("login HTTP 401", err)
        self.assertIn("--vc-host", err)
        self.assertEqual(self.values()["VC_HOST"], "")
        rc, out, err = self.run_wiz(*VCF9, "--vc-host", "vc-hand.lab", "--no-verify", lab=Lab(sddc_login=401))
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["NSX_HOST"]), ("vc-hand.lab", ""))
        self.assertIn("NSX 도구는 꺼진 채로", out)

    def test_a_discovery_timeout_names_the_whole_limit(self):
        async def slow(*args, **kwargs):
            await __import__("asyncio").sleep(1)
        with mock.patch.object(wiz, "DISCOVERY_TIMEOUT", 0.01), mock.patch.object(wiz, "_discover", side_effect=slow):
            rc, _, err = self.run_wiz(*VCF9, "--vc-host", "vc-hand.lab", "--no-verify")
        self.assertEqual(rc, 0)
        self.assertIn("0초 안에 답이 없음", err)
        self.assertEqual(wiz._why(__import__("asyncio").TimeoutError(), [], wiz.DISCOVERY_TIMEOUT), "60초 안에 답이 없음")

    def test_interactive_vcf9_asks_in_order_with_hidden_passwords(self):
        script = Script(texts=["1", "sddc-a.lab", "ops.lab", "ops-ro", "admin@local", "ro@vsphere.local", "", "n"],
                        passwords=[SECRETS["OPS_PW"], SECRETS["SDDC_PW"], SECRETS["SSO_PW"]])
        rc, out, _ = self.run_wiz("add", script=script, interactive=True, lab=Lab(vc_versions={"vc-m01.lab": "9.0.1.0"}))
        self.assertEqual(rc, 0)
        self.assertEqual(len(script.hidden), 3)
        self.assertFalse([p for p in script.asked if "비밀번호" in p])
        self.assertEqual(self.values()["VC_HOST"], "vc-m01.lab")
        self.assertIn("적용하려면: brcm-setup restart", out)

    def test_interactive_discovery_failure_asks_the_vcenter_host(self):
        script = Script(texts=["1", "sddc-a.lab", "ops.lab", "ops-ro", "admin@local", "ro@vsphere.local",
                               "vc-hand.lab", "", "y", "y"],
                        passwords=[SECRETS["OPS_PW"], SECRETS["SDDC_PW"], SECRETS["SSO_PW"]])
        rc, _, err = self.run_wiz("add", "--no-verify", script=script, interactive=True, lab=Lab(sddc_login=403))
        self.assertEqual(rc, wiz.RESTART)
        self.assertIn("읽지 못했습니다", err)
        self.assertTrue(any("vCenter 주소" in p for p in script.asked))
        self.assertEqual(self.values()["VC_HOST"], "vc-hand.lab")

    def test_yes_alone_does_not_restart(self):
        script = Script(texts=["n"])
        rc, out, _ = self.run_wiz(*vs("3", "vc8.lab"), "--yes", script=script, interactive=True)
        self.assertEqual(rc, 0)
        self.assertTrue(any("다시 시작" in p for p in script.asked))

    def test_vcf5_asks_the_vcenter_and_takes_nsx_from_sddc_manager(self):
        lab = Lab(vc_versions={"vc5.lab": "8.0.2.00100"}, sddc_version="5.2.0.0-1")
        rc, out, err = self.run_wiz("add", "--type", "2", "--ops-host", "ops.lab", "--ops-user", "o",
                                    "--ops-password-env", "OPS_PW", "--sddc-host", "sddc-a.lab", "--sddc-user", "a",
                                    "--sddc-password-env", "SDDC_PW", "--vc-host", "vc5.lab", "--vc-user", "ro",
                                    "--vc-password-env", "VC_PW", lab=lab)
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["VC_PASSWORD"]), ("vc5.lab", "ro", SECRETS["VC_PW"]))
        self.assertIn("SDDC Manager 가 알려 준 vc-m01.lab", err)
        self.assertEqual((v["NSX_HOST"], v["NSX_USER"], v["NSX_PASSWORD"]), ("nsx-m01.lab", "ro", SECRETS["VC_PW"]))
        self.assertEqual((v["BRCM_PRIMARY_VERSION"], v["BRCM_PRIMARY_SDDC"]), ("vcf-5", "sddc-a.lab"))
        self.assertIn("VCF 5.x 와 맞습니다", out)

    def test_vcf5_nsx_own_account_and_no_nsx(self):
        common = ("add", "--type", "2", "--ops-host", "ops.lab", "--ops-user", "o", "--ops-password-env", "OPS_PW",
                  "--sddc-host", "sddc-a.lab", "--sddc-user", "a", "--sddc-password-env", "SDDC_PW",
                  "--vc-user", "ro", "--vc-password-env", "VC_PW", "--no-verify")
        rc, _, _ = self.run_wiz(*common, "--nsx-user", "nsx-ro", "--nsx-password-env", "NSX_PW")
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual(v["VC_HOST"], "vc-m01.lab")
        self.assertEqual((v["NSX_USER"], v["NSX_PASSWORD"]), ("nsx-ro", SECRETS["NSX_PW"]))
        shutil.copy(TEMPLATE, self.env)
        rc, out, _ = self.run_wiz(*common, lab=Lab(nsx=False))
        self.assertEqual(rc, 0)
        self.assertEqual(self.values()["NSX_HOST"], "")
        self.assertIn("NSX 도구는 꺼진 채로", out)

    def test_a_second_vcf_is_a_fleet_member_and_operations_stays(self):
        self.run_wiz(*VCF9, "--no-verify")
        rc, out, _ = self.run_wiz(*SECOND)
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual(v["FLEET_SDDC_MANAGERS"], "sddc-b.lab")
        self.assertEqual(v["FLEET_SDDC_1_VERSION"], "vcf-5")
        self.assertEqual((v["FLEET_SDDC_USER"], v["FLEET_SDDC_PASSWORD"]), ("fleet-admin@local", SECRETS["SDDC_PW"]))
        self.assertEqual(v["OPS_HOST"], "ops.lab")
        self.assertIn("Operations 는 하나만 씁니다", out)
        self.assertEqual(self.lab.logins, [("fleet-admin@local", SECRETS["SDDC_PW"])])
        for again in ("sddc-b.lab", "sddc-a.lab"):
            rc, out, _ = self.run_wiz("add", "--type", "1", "--sddc-host", again)
            self.assertIn("이미 등록되어 있습니다", out)

    def test_an_sddc_manager_whose_vcenter_is_the_primarys_is_recorded_not_fleeted(self):
        # VC + Operations by hand (c04): the SDDC Manager added later is the primary's own.
        self.seed(VC_HOST="vc-m01.lab", VC_USER="a@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab",
                  OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"])
        rc, out, _ = self.run_wiz(*VCF9)
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["BRCM_PRIMARY_SDDC"], v["BRCM_PRIMARY_PLATFORM"]), ("sddc-a.lab", "vcf"))
        self.assertNotIn("FLEET_SDDC_MANAGERS", v)
        self.assertNotIn("FLEET_SDDC_PASSWORD", v)
        self.assertEqual(v["VC_USER"], "a@vsphere.local")       # nothing else of the primary changes

    def test_dry_run_touches_no_network(self):
        # R706-8: a dry run signed in to SDDC Manager (and read four lists).
        before = self.raw()
        rc, out, _ = self.run_wiz(*VCF9, "--dry-run")
        self.assertEqual(rc, 0)
        self.assertEqual(self.lab.seen, [])
        self.assertEqual(self.raw(), before)
        self.assertIn("접속하지 않습니다", out)
        self.assertIn("VC_HOST: (비어 있음) -> (저장할 때 SDDC Manager 에서 읽음)", out)
        rc, out, _ = self.run_wiz(*SECOND[:5], "--dry-run")
        self.assertEqual(self.lab.seen, [])

    def test_a_hand_written_vvf_is_a_vsphere_primary_like_any_other(self):
        # R706-10 made OPS + PLATFORM=legacy (VVF) a case of its own: the VCF went into the fleet list and the
        # guidance "remove the vSphere first" then left it with no mounted vCenter (R706r3-2, w01). VVF is not
        # supported (admin, 2026-11-17): another vCenter than the VCF's gets the guidance, nothing changes.
        self.seed(VC_HOST="vc8.lab", VC_USER="a@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab",
                  OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"], BRCM_PRIMARY_PLATFORM="legacy")
        before = self.raw()
        rc, out, err = self.run_wiz(*VCF9, "--sddc-host", "sddc-b.lab", "--no-verify")
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertNotIn("VVF 등", out + err)
        self.assertIn("vSphere + Operations(VVF) 배치는 아직 지원하지 않음", err)
        self.assertIn("1. brcm-setup infra remove vc8.lab", err)
        # The guidance, followed, gives a VCF primary with its own Operations -- and nothing in the fleet list.
        self.assertEqual(self.run_wiz("remove", "vc8.lab", "--yes")[0], 0)
        self.assertEqual(self.run_wiz(*VCF9, "--sddc-host", "sddc-b.lab", "--no-verify")[0], 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["OPS_HOST"], v["BRCM_PRIMARY_PLATFORM"]), ("vc-b01.lab", "ops.lab", "vcf"))
        self.assertNotIn("FLEET_SDDC_MANAGERS", v)
        # The same vCenter as the VCF's: it is the VCF, its Operations replaced and said.
        shutil.copy(TEMPLATE, self.env)
        self.seed(VC_HOST="vc-m01.lab", VC_USER="a@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops-old.lab",
                  OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"], BRCM_PRIMARY_PLATFORM="legacy")
        rc, out, err = self.run_wiz(*VCF9, "--no-verify")
        self.assertEqual(rc, 0, err)
        self.assertIn("이미 있던 Operations(ops-old.lab)를 이 VCF 의 Operations(ops.lab)로 바꿉니다", out)
        self.assertEqual((self.values()["BRCM_PRIMARY_PLATFORM"], self.values()["OPS_HOST"]), ("vcf", "ops.lab"))


class TestPrimaryVcenterAndVcf(Base):
    """R706-2: a VCF added while VC_HOST names a vCenter."""

    def test_the_vcfs_own_vcenter_is_not_moved(self):
        # c03: VC_HOST by hand (first boot), no platform; it is this VCF's management vCenter.
        self.seed(VC_HOST="vc-m01.lab", VC_USER="administrator@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"])
        rc, out, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertNotIn("FLEET_LEGACY_VCENTERS", v)
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["BRCM_PRIMARY_PLATFORM"]), ("vc-m01.lab", "ro@vsphere.local", "vcf"))
        self.assertIn("옮기지 않고 계정·종류만 바꿉니다", out)
        rc, out, _ = self.run_wiz("list")
        self.assertIn("등록된 인프라 1개", out)


class TestNoMoveNoPromote(Base):
    """Admin decision 2026-11-17 (3): the wizard no longer moves the primary into a legacy place nor raises a
    legacy to primary. It changes nothing and says which keys or commands do it."""

    def test_a_legacy_primary_is_not_moved_and_the_way_is_said(self):
        # c02: a vSphere 7 primary, then a VCF whose management vCenter is another one. Earlier rounds moved
        # vc7 (with --move-primary); now nothing changes, whatever is answered.
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))
        before = self.raw()
        for extra, script, interactive in (((), None, False), (("--yes",), None, False),
                                           ((), Script(texts=["y"] * 5), True)):
            rc, out, err = self.run_wiz(*VCF9, "--no-verify", "--no-restart", *extra, script=script,
                                        interactive=interactive)
            self.assertEqual(rc, 1)
            self.assertEqual(self.raw(), before)
            self.assertIn("옮기지 않습니다 -- 아무것도 바꾸지 않았습니다", err)
            self.assertIn("이렇게 바꾸세요", err)
            self.assertIn("brcm-setup infra remove vc7.lab", err)
            self.assertIn("brcm-setup infra add --type 1 --sddc-host sddc-a.lab", err)
            self.assertIn("brcm-setup infra add --type 4 --vc-host vc7.lab", err)   # its recorded type
            self.assertIn("FLEET_LEGACY_<n>_USER", err)
            if script:
                self.assertFalse([p for p in script.asked if "옮길까요" in p])

    def test_an_unconfirmed_vcenter_is_not_moved_either(self):
        # c22: VC_HOST by hand, no platform, another vCenter than the VCF's.
        self.seed(VC_HOST="vc-x.lab", VC_USER="administrator@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"])
        before = self.raw()
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertIn("VCF 여부 미확인", err)
        self.assertIn("--type 3|4 --vc-host vc-x.lab", err)

    def test_following_the_guidance_gives_the_layout(self):
        # The three commands the guidance names do what the old --move-primary did, with the account typed again.
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))
        self.assertEqual(self.run_wiz("remove", "vc7.lab", "--yes")[0], 0)
        self.assertEqual(self.run_wiz(*VCF9, "--no-verify")[0], 0)
        self.assertEqual(self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))[0], 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["BRCM_PRIMARY_PLATFORM"], v["FLEET_LEGACY_VCENTERS"]), ("vc-m01.lab", "vcf", "vc7.lab"))
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual((cfg.legacy_account(0).source, cfg.legacy_account(0).user), ("FLEET_LEGACY_1_*", "ro7"))

    def test_the_old_flags_are_refused_with_the_reason(self):
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))
        before = self.raw()
        for argv in ([*VCF9, "--move-primary"], ["remove", "vc7.lab", "--promote"], ["remove", "vc7.lab", "--promote=1"]):
            with self.assertRaises(SystemExit) as cm:
                wiz.main(["--env", self.env, *argv], io=wiz.IO())
            self.assertIn("없어졌습니다", str(cm.exception.code))
        self.assertEqual(self.raw(), before)
        self.assertNotIn("--move-primary", wiz.parser().format_help())

    def test_removing_the_primary_with_legacy_left_changes_nothing_and_says_how(self):
        # c06/n05: the round-2 wizard raised the first legacy (--promote); now it explains it.
        self.run_wiz(*vs("3", "vc8.lab"))
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))
        self.seed(FLEET_LEGACY_VCENTERS="vc7.lab,vc6.lab")       # vc6 borrows VC_* (no numbered account)
        before = self.raw()
        for script, interactive in ((None, False), (Script(texts=["y"] * 4), True)):
            rc, _, err = self.run_wiz("remove", "vc8.lab", "--yes", script=script, interactive=interactive)
            self.assertEqual(rc, 1)
            self.assertEqual(self.raw(), before)
            self.assertIn("지우지 않았습니다. 마법사는 레거시를 주 인프라로 올리지 않습니다", err)
            self.assertIn("VC_HOST=vc7.lab", err)
            self.assertIn("BRCM_PRIMARY_VERSION=vsphere-7.0", err)
            self.assertIn("FLEET_LEGACY_1_USER·FLEET_LEGACY_1_PASSWORD·FLEET_LEGACY_1_VERSION 줄을 지웁니다", err)
            self.assertIn("VC_* 를 빌려 쓰던 vc6.lab", err)
            self.assertNotIn("OPS_HOST", err)                    # a vSphere primary has none to empty
        # Alone, the primary simply goes (nothing leans on it).
        self.run_wiz("remove", "vc7.lab", "--yes")
        self.run_wiz("remove", "vc6.lab", "--yes")
        self.assertEqual(self.run_wiz("remove", "vc8.lab", "--yes")[0], 0)
        self.assertEqual(self.values()["VC_HOST"], "")


# ---------------------------------------------------------------- list / remove
class TestListRemove(Base):
    def setUp(self):
        super().setUp()
        self.run_wiz(*VCF9, "--no-verify")
        self.run_wiz(*SECOND)
        for n, host in enumerate(("a.lab", "b.lab", "c.lab")):
            self.run_wiz(*vs("4", host, "VC2_PW", f"u{n}"))

    def test_list_shows_hosts_and_which_keys_are_set(self):
        rc, out, _ = self.run_wiz("list")
        self.assertEqual(rc, 0)
        self.assertIn("등록된 인프라 5개", out)
        self.assertIn("sddc-a.lab  [VCF 9.x]  (주, VC_HOST)", out)
        self.assertIn("vCenter vc-m01.lab", out)
        self.assertIn("NSX_PASSWORD 있음", out)
        self.assertIn("sddc-b.lab  [VCF 5.x]  (추가 VCF, FLEET_SDDC_MANAGERS 자리 1)", out)
        self.assertIn("b.lab  [vSphere 7.0]  (레거시, FLEET_LEGACY_VCENTERS 자리 2)", out)
        self.assertIn("PASSWORD: FLEET_LEGACY_2_PASSWORD 에서", out)

    def test_remove_shows_the_keys_then_asks_and_keeps_the_other_places(self):
        before = self.raw()
        rc, _, _ = self.run_wiz("remove", "b.lab")
        self.assertEqual(rc, 1)                                   # no tty, no --yes
        self.assertEqual(self.raw(), before)
        script = Script(texts=["n"])
        rc, _, _ = self.run_wiz("remove", "b", script=script, interactive=True)
        self.assertEqual(self.raw(), before)
        self.assertIn("FLEET_LEGACY_2_PASSWORD: (설정됨", script.screens[0])   # R706-9: keys before the question
        rc, out, _ = self.run_wiz("remove", "b", script=Script(texts=["y", "n"]), interactive=True)
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual(v["FLEET_LEGACY_VCENTERS"], "a.lab,,c.lab")
        self.assertNotIn("FLEET_LEGACY_2_PASSWORD", v)
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual(cfg.legacy_places, [1, 3])
            self.assertEqual(cfg.legacy_account(1).user, "u2")
        self.run_wiz("remove", "c.lab", "--yes")
        self.assertEqual(self.values()["FLEET_LEGACY_VCENTERS"], "a.lab")

    def test_the_primary_vcf_goes_last_and_never_hands_its_place_on(self):
        before = self.raw()
        rc, _, err = self.run_wiz("remove", "sddc-a.lab", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("추가 VCF 를 먼저 지우고(brcm-setup infra remove sddc-b.lab)", err)
        self.assertEqual(self.raw(), before)
        rc, out, _ = self.run_wiz("remove", "sddc-b.lab", "--yes", "--dry-run")
        self.assertIn("FLEET_SDDC_1_VERSION: vcf-5 -> (줄 지움)", out)
        self.run_wiz("remove", "sddc-b.lab", "--yes")
        before = self.raw()
        rc, _, err = self.run_wiz("remove", "sddc-a.lab", "--yes", "--restart")
        self.assertEqual(rc, 1)                                   # R706-4: three legacy vCenters lean on VC_HOST
        self.assertEqual(self.raw(), before)
        self.assertIn("VC_HOST=a.lab", err)
        self.assertIn("OPS_HOST·OPS_USER·OPS_PASSWORD(와 API_*)·NSX_HOST", err)   # a VCF primary's keys to empty
        self.assertNotIn("빌려 쓰던", err)                       # all three have their own accounts
        for host in ("a.lab", "b.lab", "c.lab"):
            self.run_wiz("remove", host, "--yes")
        rc, _, _ = self.run_wiz("remove", "sddc-a.lab", "--yes")
        self.assertEqual(rc, 0)
        v = self.values()
        for key in ("VC_HOST", "VC_PASSWORD", "OPS_HOST", "OPS_PASSWORD", "NSX_HOST", "NSX_PASSWORD", "FLEET_SDDC_PASSWORD"):
            self.assertEqual(v.get(key) or "", "", key)
        self.assertNotIn("BRCM_PRIMARY_SDDC", v)


class TestHandConfigured(Base):
    """R706-3: what the gateway takes as primary is VC_HOST, not the first fleet list item."""

    def setUp(self):
        super().setUp()
        self.seed(VC_HOST="vc-m01.lab", VC_USER="a@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab",
                  OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"], NSX_HOST="nsx-a.lab", NSX_USER="admin",
                  NSX_PASSWORD=SECRETS["OLD_PW"], FLEET_SDDC_MANAGERS="sddc-b.lab", FLEET_SDDC_USER="admin@local",
                  FLEET_SDDC_PASSWORD=SECRETS["OLD_PW"])

    def test_a_listed_sddc_manager_is_another_vcf(self):
        rc, out, _ = self.run_wiz("list")
        self.assertIn("등록된 인프라 2개", out)                    # c15: one row before
        self.assertIn("ops.lab (Operations)  [VCF (종류 기록 없음)]  (주, VC_HOST)", out)
        self.assertIn("sddc-b.lab  [VCF (종류 기록 없음)]  (추가 VCF, FLEET_SDDC_MANAGERS 자리 1)", out)

    def test_removing_it_touches_only_the_fleet_keys(self):
        rc, out, _ = self.run_wiz("remove", "sddc-b.lab", "--yes")   # c21: VC/OPS/NSX were emptied
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["OPS_HOST"], v["NSX_HOST"], v["VC_PASSWORD"]),
                         ("vc-m01.lab", "ops.lab", "nsx-a.lab", SECRETS["OLD_PW"]))
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_PASSWORD"]), ("", ""))
        self.assertIn("바뀔 키 3개", out)


class TestRemoveVspherePrimary(Base):
    def test_alone_it_is_simply_emptied(self):
        self.run_wiz(*vs("3", "vc8.lab"))
        rc, _, _ = self.run_wiz("remove", "vc8.lab", "--yes")
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_PASSWORD"]), ("", ""))
        self.assertNotIn("BRCM_PRIMARY_PLATFORM", v)


# ---------------------------------------------------------------- R706r2-1: legacy vCenters that borrow VC_*
class TestBorrowers(Base):
    """A legacy vCenter with no account key of its own signs in with VC_USER/VC_PASSWORD (fleet order). Whatever
    replaces VC_* must not reach it: the round-2 wizard let it sign in with the VCF's SSO account."""

    def seed_borrower(self, vc_host="vc8.lab", **more):
        self.seed(VC_HOST=vc_host, VC_USER="vsadmin@vsphere.local", VC_PASSWORD=SECRETS["OLD_PW"],
                  FLEET_LEGACY_VCENTERS="vc7.lab", **more)

    def vc7_account(self):
        with self.gateway_env():
            acc = fleet.FleetConfig.from_env().legacy_account(0)
            return acc.source, acc.user, acc.password

    def test_n02_a_vsphere_primary_and_a_borrower_then_a_vcf(self):
        self.seed_borrower(BRCM_PRIMARY_PLATFORM="legacy")
        before = self.raw()
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 1)                                   # another vCenter: guidance, nothing moved
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.vc7_account(), ("VC_*", "vsadmin@vsphere.local", SECRETS["OLD_PW"]))

    def test_n03_the_vcfs_own_vcenter_with_a_borrower(self):
        # Same vCenter: the round-2 wizard rewrote VC_* to the SSO account and vc7 followed it.
        self.seed_borrower(vc_host="vc-m01.lab")
        before = self.raw()
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertIn("vc7.lab 은(는) 자기 계정 키가 없어 VC_USER/VC_PASSWORD 를 빌려 씁니다", err)
        self.assertIn("FLEET_LEGACY_1_USER · FLEET_LEGACY_1_PASSWORD", err)
        self.assertIn("brcm-setup infra add --type 3|4 --vc-host vc7.lab", err)
        # Given its own account, the same command goes ahead and vc7 keeps signing in as itself.
        self.seed(FLEET_LEGACY_1_USER="vsadmin@vsphere.local", FLEET_LEGACY_1_PASSWORD=SECRETS["OLD_PW"])
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.values()["VC_USER"], "ro@vsphere.local")
        self.assertEqual(self.vc7_account(), ("FLEET_LEGACY_1_*", "vsadmin@vsphere.local", SECRETS["OLD_PW"]))

    def test_half_a_borrower_is_one_too(self):
        # A shared FLEET_LEGACY_USER but the password from VC_PASSWORD: the password half would change.
        self.seed_borrower(vc_host="vc-m01.lab", FLEET_LEGACY_USER="shared-ro")
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 1)
        self.assertIn("FLEET_LEGACY_1_PASSWORD", err)
        self.assertNotIn("FLEET_LEGACY_1_USER", err)

    def test_an_unchanged_account_is_no_change(self):
        # The SSO account is the very account vc7 borrows: nothing it signs in with changes.
        self.seed(VC_HOST="vc-m01.lab", VC_USER="ro@vsphere.local", VC_PASSWORD=SECRETS["SSO_PW"],
                  FLEET_LEGACY_VCENTERS="vc7.lab")
        rc, _, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 0, err)

    def test_every_write_of_the_vc_account_goes_through_one_function(self):
        # The guard holds only if nothing else writes VC_USER/VC_PASSWORD: a set elsewhere re-opens R706r2-1.
        import ast
        with open(wiz.__file__, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        writers = set()
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "set"
                            and node.args and isinstance(node.args[0], ast.Constant)
                            and node.args[0].value in ("VC_USER", "VC_PASSWORD", "VC_HOST")):
                        writers.add(fn.name)
        self.assertEqual(writers, {"set_vc_account"})


# ---------------------------------------------------------------- R706r2-2: Operations alone is no primary
class TestOperationsOnly(Base):
    """OVA first boot can set only OPS_*. Without VC_HOST the gateway mounts no vCenter and builds no fleet copy:
    the round-2 wizard put a vSphere in a legacy place and a VCF in the fleet list there, and neither answered."""

    def test_n11_a_vsphere_becomes_the_primary_beside_it(self):
        # Admin 2026-11-17: VVF is not supported. Kept, Operations beside this vSphere made the gateway read a
        # vSphere + Operations layout (a VCF, by its rule). Turned off only when asked for: --disable-ops.
        for key in ("OPS_HOST", "API_HOST"):
            shutil.copy(TEMPLATE, self.env)
            self.seed(**{key: "ops.lab"}, OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"])
            rc, out, err = self.run_wiz(*vs("3", "vc8.lab"))
            self.assertEqual(rc, 1, err)
            self.assertIn("VVF 는 아직 지원하지 않습니다", err)
            self.assertIn("--disable-ops", err)
            rc, out, err = self.run_wiz(*vs("3", "vc8.lab", "VC_PW", "ro@vsphere.local", "--disable-ops"))
            self.assertEqual(rc, 0, err)
            v = self.values()
            self.assertEqual((v["VC_HOST"], v["VC_USER"], v["BRCM_PRIMARY_PLATFORM"]), ("vc8.lab", "ro@vsphere.local", "legacy"))
            self.assertNotIn("FLEET_LEGACY_VCENTERS", v)
            self.assertNotIn(key, v)                              # commented out, not deleted:
            self.assertIn(f"#{key}=ops.lab".encode(), self.raw())
            self.assert_vcenter_only()

    def assert_vcenter_only(self):
        """The written file as the gateway reads it: a vSphere primary, no Operations and no Logs mounted."""
        from brcm_mcp import backends
        with self.gateway_env():
            self.assertEqual(os.environ["VC_HOST"], "vc8.lab")
            self.assertFalse(fleet.FleetConfig.from_env().legacy)
            mounted = [spec.name for spec in backends.BACKENDS if backends.wanted(spec)]
            self.assertEqual(mounted, ["vcenter"])
            try:
                from brcm_mcp import infra
            except Exception as exc:  # noqa: BLE001 - the gateway's optional deps are absent
                self.skipTest(f"brcm_mcp.infra: {exc}")
            rows = infra.infras(infra._no_call, [])
            self.assertEqual([(i.platform, [s.host for s in i.sites]) for i in rows], [(infra.LEGACY, ["vc8.lab"])])

    def test_n15_a_vcf_becomes_the_primary_with_the_sso_account(self):
        self.seed(OPS_HOST="ops-first.lab", OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"])
        rc, out, err = self.run_wiz(*VCF9, "--yes", "--no-verify")
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["VC_PASSWORD"]), ("vc-m01.lab", "ro@vsphere.local", SECRETS["SSO_PW"]))
        self.assertEqual((v["OPS_HOST"], v["BRCM_PRIMARY_SDDC"]), ("ops.lab", "sddc-a.lab"))
        self.assertIn("이미 있던 Operations(ops-first.lab)를 이 VCF 의 Operations(ops.lab)로 바꿉니다", out)
        for key in ("FLEET_SDDC_MANAGERS", "FLEET_SDDC_USER", "FLEET_SDDC_PASSWORD"):
            self.assertNotIn(key, v)

    def test_list_says_it_is_not_an_infrastructure(self):
        self.seed(OPS_HOST="ops.lab", OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"])
        rc, out, _ = self.run_wiz("list")
        self.assertIn("Operations(ops.lab)만 있고 주 vCenter(VC_HOST)가 없습니다", out)
        self.assertIn("등록된 인프라가 없습니다", out)
        # A fleet list without VC_HOST: shown, with the warning that the gateway does not serve it.
        self.seed(FLEET_LEGACY_VCENTERS="vc7.lab", FLEET_LEGACY_USER="u", FLEET_LEGACY_PASSWORD=SECRETS["VC2_PW"])
        rc, out, err = self.run_wiz("list")
        self.assertIn("등록된 인프라 1개", out)
        self.assertIn("게이트웨이가 아래 레거시·추가 VCF 를 띄우지 않습니다", err)

    def test_a_legacy_or_second_vcf_needs_a_mounted_vcenter(self):
        # VC_HOST that is no host name: the gateway cannot mount it, so nothing may lean on it.
        self.seed(VC_HOST=f"https://u:{SECRETS['URL_PW']}@vc8.lab", VC_USER="u", VC_PASSWORD=SECRETS["OLD_PW"],
                  BRCM_PRIMARY_PLATFORM="vcf", OPS_HOST="ops.lab", OPS_USER="a", OPS_PASSWORD=SECRETS["OLD_PW"])
        before = self.raw()
        for argv in (vs("4", "vc7.lab", "VC2_PW"), SECOND):
            rc, _, err = self.run_wiz(*argv)
            self.assertEqual(rc, 1)
            self.assertIn("주 vCenter(VC_HOST)가 호스트 이름이 아닙니다", err)
        self.assertEqual(self.raw(), before)

    def test_an_api_alias_beside_a_vcf_primary_is_said(self):
        self.seed(VC_HOST="vc-m01.lab", VC_USER="a", VC_PASSWORD=SECRETS["OLD_PW"])
        self.append("API_HOST=ops-old.lab\n")
        rc, out, _ = self.run_wiz("list")
        self.assertIn("ops-old.lab (Operations)", out)
        self.assertIn("API_HOST 가 OPS_HOST 보다 먼저 읽힘", out)


# ---------------------------------------------------------------- the newest VCF is the primary (admin 2026-11-17)
VCF5_PRIMARY = ("add", "--type", "2", "--ops-host", "ops.lab", "--ops-user", "o", "--ops-password-env", "OPS_PW",
                "--sddc-host", "sddc-a.lab", "--sddc-user", "a", "--sddc-password-env", "SDDC_PW",
                "--vc-user", "ro5", "--vc-password-env", "VC_PW", "--no-verify")
NEWER = ("add", "--type", "1", "--sddc-host", "sddc-b.lab", "--sddc-user", "fleet-admin@local",
         "--sddc-password-env", "SDDC_PW", "--sso-user", "sso9@vsphere.local", "--sso-password-env", "SSO_PW",
         "--no-verify")
VERSIONS = {"sddc-a.lab": "5.2.1.0-1", "sddc-b.lab": "9.0.1.0-1"}


class TestNewestVcf(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_wiz(*VCF5_PRIMARY, lab=Lab(sddc_versions=VERSIONS))[0], 0)
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))
        self.legacy = {k: v for k, v in self.values().items() if k.startswith("FLEET_LEGACY_")}

    def newlab(self):
        return Lab(sddc_versions=VERSIONS)

    def assert_not_swapped(self):
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["BRCM_PRIMARY_SDDC"], v["BRCM_PRIMARY_VERSION"]),
                         ("vc-m01.lab", "ro5", "sddc-a.lab", "vcf-5"))
        return v

    def test_confirmed_the_newer_vcf_takes_the_primary_and_the_old_one_joins_the_fleet(self):
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=self.newlab())
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["VC_PASSWORD"]), ("vc-b01.lab", "sso9@vsphere.local", SECRETS["SSO_PW"]))
        self.assertEqual((v["NSX_HOST"], v["NSX_USER"], v["NSX_PASSWORD"]), ("nsx-m01.lab", "sso9@vsphere.local", SECRETS["SSO_PW"]))
        self.assertEqual((v["BRCM_PRIMARY_PLATFORM"], v["BRCM_PRIMARY_VERSION"], v["BRCM_PRIMARY_SDDC"]),
                         ("vcf", "vcf-9", "sddc-b.lab"))
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_1_VERSION"]), ("sddc-a.lab", "vcf-5"))
        self.assertEqual((v["FLEET_SDDC_USER"], v["FLEET_SDDC_PASSWORD"]), ("fleet-admin@local", SECRETS["SDDC_PW"]))
        self.assertEqual((v["OPS_HOST"], v["OPS_USER"]), ("ops.lab", "o"))           # Operations stays one
        self.assertEqual({k: x for k, x in v.items() if k.startswith("FLEET_LEGACY_")}, self.legacy)
        self.assertIn("더 새로운 VCF 입니다: 지금 주 VCF sddc-a.lab [VCF 5.x] -> sddc-b.lab [VCF 9.x]", out)
        self.assertFalse([s for s in self.lab.seen if s[2] == "/v1/credentials"])
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual((cfg.managers, cfg.legacy), (["sddc-a.lab"], ["vc7.lab"]))
            self.assertEqual(cfg.legacy_account(0).user, "ro7")
        rc, out, _ = self.run_wiz("list")
        self.assertIn("sddc-b.lab  [VCF 9.x]  (주, VC_HOST)", out)
        self.assertIn("sddc-a.lab  [VCF 5.x]  (추가 VCF, FLEET_SDDC_MANAGERS 자리 1)", out)

    def test_without_confirmation_it_is_an_additional_vcf_with_a_hint(self):
        for extra in ((), ("--yes",)):                            # --yes saves; it does not swap
            shutil.copy(TEMPLATE, self.env)
            self.setUp_again()
            rc, out, _ = self.run_wiz(*NEWER, *extra, lab=self.newlab())
            self.assertEqual(rc, 0)
            v = self.assert_not_swapped()
            self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_1_VERSION"]), ("sddc-b.lab", "vcf-9"))
            self.assertIn("확인하지 않아 주 VCF 를 바꾸지 않았습니다", out)
            self.assertIn("brcm-setup infra remove sddc-b.lab 뒤 brcm-setup infra add --type 1 --sddc-host sddc-b.lab "
                          "--swap-primary", out)

    def setUp_again(self):
        self.run_wiz(*VCF5_PRIMARY, lab=Lab(sddc_versions=VERSIONS))
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))

    def test_interactive_shows_the_change_before_asking(self):
        script = Script(texts=["n", "y", "n"], passwords=[])
        rc, out, _ = self.run_wiz(*NEWER, script=script, interactive=True, lab=self.newlab())
        self.assertEqual(rc, 0)
        question = next(n for n, p in enumerate(script.asked) if "주 VCF 를 sddc-b.lab 로 바꿀까요" in p)
        self.assertIn("추가 VCF(FLEET_SDDC_MANAGERS)가 되어", script.screens[question])
        self.assertIn("[y/N]", script.asked[question])               # no is the default
        self.assert_not_swapped()
        shutil.copy(TEMPLATE, self.env)
        self.setUp_again()
        # Yes, then Enter at the Operations question: Operations stays, and the operator is told so.
        script = Script(texts=["y", "", "y", "n"])
        rc, out, err = self.run_wiz(*NEWER, script=script, interactive=True, lab=self.newlab())
        self.assertEqual(rc, 0)
        self.assertEqual((self.values()["BRCM_PRIMARY_SDDC"], self.values()["OPS_HOST"]), ("sddc-b.lab", "ops.lab"))
        self.assertIn("새 주 VCF 의 VCF Operations 주소 (Enter = 지금 것 그대로) [ops.lab]: ", script.asked)
        self.assertIn("Operations 는 그대로 ops.lab 입니다 -- 옛 주 VCF(sddc-a.lab)의 Operations 이면", err)

    def test_a_dry_run_never_swaps_and_touches_no_network(self):
        before = self.raw()
        rc, out, _ = self.run_wiz(*NEWER, "--swap-primary", "--dry-run", lab=self.newlab())
        self.assertEqual(rc, 0)
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.lab.seen, [])
        self.assertIn("--dry-run 은 주 VCF 를 바꾸지 않습니다", out)
        self.assertIn("--dry-run 없이 다시 실행하세요", out)
        self.assertIn("FLEET_SDDC_MANAGERS: (없음) -> sddc-b.lab", out)
        self.assertNotIn("VC_HOST:", out)

    def test_an_older_or_equal_vcf_is_only_added(self):
        shutil.copy(TEMPLATE, self.env)
        self.run_wiz(*VCF9, "--no-verify")
        for kind in ("2", "1"):
            argv = ("add", "--type", kind, "--sddc-host", f"sddc-{kind}x.lab", "--sddc-user", "f",
                    "--sddc-password-env", "SDDC_PW", "--swap-primary")
            rc, out, _ = self.run_wiz(*argv)
            self.assertEqual(rc, 0)
            self.assertNotIn("더 새로운", out)
            self.assertNotIn("--swap-primary", out)
            self.assertEqual(self.values()["BRCM_PRIMARY_SDDC"], "sddc-a.lab")

    def test_what_must_be_known_before_swapping(self):
        cases = (
            # (seed, lab, patch the vCenter read, expected words)
            ({"BRCM_PRIMARY_SDDC": ""}, self.newlab(), None, "BRCM_PRIMARY_SDDC"),
            ({}, Lab(sddc_versions={"sddc-b.lab": "5.2.0"}), None, "고른 VCF 9.x 와 맞지 않습니다"),
            ({}, Lab(sddc_versions={"sddc-b.lab": ""}), None, "버전을 알려 주지 않아"),
            ({}, Lab(sddc_login=401), None, "SDDC Manager 를 읽지 못해"),
            ({"BRCM_PRIMARY_VERSION": ""}, self.newlab(), ("", "로그인 HTTP 401"), "버전을 알 수 없어 비교하지 않습니다"),
            ({"FLEET_LEGACY_1_USER": "", "FLEET_LEGACY_1_PASSWORD": ""}, self.newlab(), None, "주 VCF 를 바꾸지 않습니다"),
        )
        for seed, lab, read, words in cases:
            shutil.copy(TEMPLATE, self.env)
            self.setUp_again()
            self.seed(**seed)
            primary = {k: self.values().get(k) for k in ("VC_HOST", "VC_USER", "VC_PASSWORD", "NSX_HOST",
                                                          "BRCM_PRIMARY_SDDC", "BRCM_PRIMARY_VERSION")}
            args = [*NEWER, "--swap-primary"]
            with mock.patch.object(wiz, "vcenter_version", return_value=read) if read else mock.patch.object(wiz, "TIMEOUT", wiz.TIMEOUT):
                rc, out, err = self.run_wiz(*args, lab=lab)
            self.assertEqual(rc, 0, (words, err))
            self.assertIn(words, out + err)
            self.assertEqual({k: self.values().get(k) for k in primary}, primary)
            self.assertIn("sddc-b.lab", self.values()["FLEET_SDDC_MANAGERS"])

    def test_the_primary_version_read_from_its_vcenter_when_not_recorded(self):
        # Hand-configured primary VCF: no BRCM_PRIMARY_VERSION; its vCenter says 8.0 -> VCF 5, older than 9.
        self.seed(BRCM_PRIMARY_VERSION="")
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=Lab(sddc_versions=VERSIONS, vc_versions={"vc-m01.lab": "8.0.3"}))
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["BRCM_PRIMARY_SDDC"], v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_1_VERSION"]),
                         ("sddc-b.lab", "sddc-a.lab", "vcf-5"))
        self.assertIn(("POST", "vc-m01.lab", "/api/session"), self.lab.seen)

    def test_generations_are_ordered_and_follow_the_gateway(self):
        self.assertEqual([wiz.recorded_generation(k) for k in ("vcf-9", "VCF-5", "vcf-4", "vsphere-8.0", "", "vcf-x")],
                         [9, 5, 4, None, None, None])
        # VCF 5.x is newer than a hand-recorded VCF 4.x (vCenter 7.0).
        shutil.copy(TEMPLATE, self.env)
        self.seed(VC_HOST="vc4.lab", VC_USER="a", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab", OPS_USER="o",
                  OPS_PASSWORD=SECRETS["OLD_PW"], BRCM_PRIMARY_PLATFORM="vcf", BRCM_PRIMARY_VERSION="vcf-4",
                  BRCM_PRIMARY_SDDC="sddc-a.lab")
        rc, out, err = self.run_wiz("add", "--type", "2", "--sddc-host", "sddc-b.lab", "--sddc-user", "f",
                                    "--sddc-password-env", "SDDC_PW", "--vc-user", "ro5b", "--vc-password-env", "VC_PW",
                                    "--swap-primary", "--no-verify", lab=Lab(sddc_versions={"sddc-b.lab": "5.2.1"}))
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["VC_USER"], v["BRCM_PRIMARY_VERSION"]), ("vc-b01.lab", "ro5b", "vcf-5"))
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_1_VERSION"]), ("sddc-a.lab", "vcf-4"))

    def test_a_vvf_primary_takes_no_part(self):
        # Even with an SDDC Manager written by hand beside it: VCF and VCF swap, a vSphere never does. A vSphere
        # primary (VVF is not supported) gets the guidance of any vSphere primary and nothing changes.
        shutil.copy(TEMPLATE, self.env)
        self.seed(VC_HOST="vc8.lab", VC_USER="a", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab", OPS_USER="o",
                  OPS_PASSWORD=SECRETS["OLD_PW"], BRCM_PRIMARY_PLATFORM="legacy", BRCM_PRIMARY_VERSION="vcf-5",
                  BRCM_PRIMARY_SDDC="sddc-a.lab")
        before = self.raw()
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", "--ops-host", "ops9.lab", "--ops-user", "o9",
                                    "--ops-password-env", "OPS_PW", lab=self.newlab())
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertNotIn("더 새로운", out)
        self.assertIn("마법사는 지금 주 인프라를 레거시로 옮기지 않습니다", err)

    def test_a_new_primary_without_nsx_leaves_no_old_nsx_behind(self):
        # The old primary's NSX and its account are now read through its SDDC Manager; left in NSX_*, the NSX
        # tools would answer for the old VCF beside the new primary's vCenter (mutation S12).
        lab = Lab(sddc_versions=VERSIONS, nsx=False)
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=lab)
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["NSX_HOST"], v["NSX_USER"], v["NSX_PASSWORD"]), ("vc-b01.lab", "", "", ""))
        self.assertIn("NSX 도구는 꺼진 채로", out)

    def test_an_old_sddc_already_in_the_fleet_list_is_not_added_twice(self):
        # The 4a layout by hand: the primary's own SDDC Manager also in FLEET_SDDC_MANAGERS.
        self.seed(FLEET_SDDC_MANAGERS="sddc-a.lab", FLEET_SDDC_USER="fleet-admin@local", FLEET_SDDC_PASSWORD=SECRETS["SDDC_PW"])
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=self.newlab())
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["BRCM_PRIMARY_SDDC"]), ("sddc-a.lab", "sddc-b.lab"))
        self.assertIn("이미 FLEET_SDDC_MANAGERS 자리 1 에 있습니다", out)


# ---------------------------------------------------------------- round-2 P3 items
class TestRound2Small(Base):
    def test_r4_an_unrecorded_primary_sddc_is_said_not_guessed(self):
        # n04: VC/OPS/NSX by hand + the primary's own SDDC Manager in the fleet list, BRCM_PRIMARY_SDDC empty.
        self.seed(VC_HOST="vc-m01.lab", VC_USER="a", VC_PASSWORD=SECRETS["OLD_PW"], OPS_HOST="ops.lab", OPS_USER="o",
                  OPS_PASSWORD=SECRETS["OLD_PW"], FLEET_SDDC_MANAGERS="sddc-a.lab", FLEET_SDDC_USER="f",
                  FLEET_SDDC_PASSWORD=SECRETS["SDDC_PW"])
        rc, out, _ = self.run_wiz("list")
        self.assertIn("VC_HOST(vc-m01.lab)이면 게이트웨이는 주 VCF 와 한 인프라로 세고, 지우면 주 VCF 의 워크로드 도메인이 빠짐", out)
        self.seed(BRCM_PRIMARY_SDDC="sddc-a.lab")
        rc, out, _ = self.run_wiz("list")
        self.assertNotIn("워크로드 도메인이 빠짐", out)

    def test_r5_duplicate_definitions_are_named_not_shown(self):
        # c12: the template's "VC_HOST=" and a later "VC_HOST = old.lab" -- the service reads one, check the other.
        self.append(f"VC_HOST = old.lab\nVC_PASSWORD='{SECRETS['OLD_PW']}'\nVC_PASSWORD='other-pw'\nMCP_PORT=9\n")
        rc, out, err = self.run_wiz("list")
        self.assertIn("VC_HOST 이(가) 여러 줄에 서로 다른 값으로 있습니다", err)
        self.assertIn("VC_PASSWORD 이(가) 여러 줄에", err)
        self.assertNotIn("MCP_PORT", err)                           # not a key that says what is registered
        self.assertNotIn("old.lab", err)
        self.assertEqual(wiz.duplicates(wiz.EnvFile(TEMPLATE)), [])

    def test_r6_remove_does_not_repeat_the_name(self):
        self.run_wiz(*vs("3", "vc8.lab"))
        self.run_wiz(*vs("4", "vc7.a.lab", "VC2_PW"))
        self.run_wiz(*vs("4", "vc7.b.lab", "VC2_PW"))
        for name in (SECRETS["OLD_PW"], "second-vcenter-pw-typo"):
            rc, _, err = self.run_wiz("remove", name, "--yes")
            self.assertEqual(rc, 1)
            self.assertIn("입력한 이름은 표시하지 않습니다", err)
            self.assertNotIn(name, err)
        rc, _, err = self.run_wiz("remove", "vc7", "--yes")
        self.assertIn("입력한 이름에 맞는 인프라가 2개입니다", err)

    def test_r7_a_dry_run_placeholder_is_never_written(self):
        # Mutation R05: render() refusing PENDING is the last guard between a dry run's "(read later)" and the file.
        env = wiz.EnvFile(self.env)
        env.set("VC_HOST", wiz.PENDING)
        before = self.raw()
        with self.assertRaises(RuntimeError):
            env.save()
        self.assertEqual(self.raw(), before)
        self.assertEqual([f for f in os.listdir(self.dir) if f != "brcm-mcp.env"], [])

    def test_r7_the_fleet_entry_is_what_goes_when_it_is_also_the_primarys(self):
        # Mutation R07: BRCM_PRIMARY_SDDC and FLEET_SDDC_MANAGERS name one SDDC Manager -- remove takes the fleet entry.
        self.run_wiz(*VCF9, "--no-verify")
        self.seed(FLEET_SDDC_MANAGERS="sddc-a.lab", FLEET_SDDC_USER="f", FLEET_SDDC_PASSWORD=SECRETS["SDDC_PW"])
        rc, out, _ = self.run_wiz("remove", "sddc-a.lab", "--yes")
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["VC_HOST"], v["BRCM_PRIMARY_SDDC"]), ("", "vc-m01.lab", "sddc-a.lab"))

    def test_r7_a_control_character_in_an_account_name_is_refused(self):
        # Mutation R09: the user name is checked like the password -- a line break would cut the file.
        before = self.raw()
        for user in ("ro\nVC_HOST=evil", "ro\x1b[2J", "ro\x0bx"):
            rc, _, err = self.run_wiz(*vs("3", "vc8.lab", "VC_PW", user))
            self.assertEqual(rc, 1)
            self.assertIn("제어 문자", err)
        self.assertEqual(self.raw(), before)


# ---------------------------------------------------------------- round 3 (review 6923753889, admin 2026-11-17)
class Round3(Base):
    """A VCF 5 primary with Operations ops.lab and its SDDC Manager sddc-a, a legacy vc7 with its own account."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_wiz(*VCF5_PRIMARY, lab=Lab(sddc_versions=VERSIONS))[0], 0)
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW", "ro7"))

    def primary(self):
        v = self.values()
        return tuple(v.get(k) for k in ("VC_HOST", "VC_USER", "BRCM_PRIMARY_SDDC", "BRCM_PRIMARY_VERSION", "OPS_HOST"))

    OLD = ("vc-m01.lab", "ro5", "sddc-a.lab", "vcf-5", "ops.lab")


class TestOldSddcAccount(Round3):
    """R706r3-1: the swap moves the old primary's SDDC Manager into FLEET_SDDC_MANAGERS, which the gateway signs
    in to with the shared FLEET_SDDC_* account at every start. An account it refuses dropped the old VCF."""

    def test_a_refused_shared_account_keeps_the_primary_and_adds_the_new_vcf(self):
        lab = Lab(sddc_versions=VERSIONS, sddc_reject=("sddc-a.lab",))
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=lab)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.primary(), self.OLD)
        v = self.values()
        self.assertEqual((v["FLEET_SDDC_MANAGERS"], v["FLEET_SDDC_1_VERSION"]), ("sddc-b.lab", "vcf-9"))
        self.assertIn("공용 FLEET_SDDC 계정이 지금 주 VCF 의 SDDC Manager sddc-a.lab 에서 로그인 실패", out)
        self.assertIn("두 SDDC Manager 모두 같은 ADMIN 계정이어야 교체할 수 있습니다", out)
        self.assertIn("이렇게 고치세요: sddc-a.lab 에 같은 ADMIN 계정", out)
        self.assertNotIn("더 새로운 VCF 입니다", out)              # refused before the question
        # Sign-in only: no list beyond it, never /v1/credentials.
        self.assertEqual([s for s in lab.seen if s[1] == "sddc-a.lab"], [("POST", "sddc-a.lab", "/v1/tokens")])
        self.assertFalse([s for s in lab.seen if s[2] == "/v1/credentials"])
        with self.gateway_env():
            cfg = fleet.FleetConfig.from_env()
            self.assertEqual((cfg.managers, cfg.user), (["sddc-b.lab"], "fleet-admin@local"))

    def test_the_account_that_signs_in_is_the_one_the_fleet_will_use(self):
        # A shared account already in the file is the one tried on the old SDDC Manager too.
        self.seed(FLEET_SDDC_USER="shared-admin@local", FLEET_SDDC_PASSWORD=SECRETS["OLD_PW"])
        lab = Lab(sddc_versions=VERSIONS)
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=lab)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.values()["BRCM_PRIMARY_SDDC"], "sddc-b.lab")
        self.assertEqual([s for s in lab.seen if s[1] == "sddc-a.lab"],
                         [("POST", "sddc-a.lab", "/v1/tokens"), ("GET", "sddc-a.lab", "/v1/domains")])
        self.assertEqual(set(lab.logins), {("shared-admin@local", SECRETS["OLD_PW"])})
        self.assertFalse([s for s in lab.seen if s[2] == "/v1/credentials"])

    def test_interactive_a_refused_account_asks_nothing_about_the_swap(self):
        script = Script(texts=["y", "n"])
        rc, out, _ = self.run_wiz(*NEWER, script=script, interactive=True,
                                  lab=Lab(sddc_versions=VERSIONS, sddc_reject=("sddc-a.lab",)))
        self.assertEqual(rc, 0)
        self.assertFalse([p for p in script.asked if "바꿀까요" in p])
        self.assertEqual(self.primary(), self.OLD)


class TestSwapOperations(Round3):
    """Admin decision 2026-11-17 (2): on a swap, Operations may follow the new primary."""

    def test_ops_host_with_its_account_switches_operations(self):
        self.append("API_USER=old-api\n")                       # read before OPS_USER: it must go with the old account
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", "--ops-host", "ops9.lab", "--ops-user", "o9",
                                    "--ops-password-env", "NSX_PW", lab=Lab(sddc_versions=VERSIONS))
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["OPS_HOST"], v["OPS_USER"], v["OPS_PASSWORD"]), ("ops9.lab", "o9", SECRETS["NSX_PW"]))
        self.assertEqual(v["BRCM_PRIMARY_SDDC"], "sddc-b.lab")
        self.assertNotIn("API_USER", v)
        self.assertIn("Operations 를 ops.lab 에서 새 주 VCF 의 Operations(ops9.lab)로 바꿉니다", out)
        self.assertIn("Logs 는 LOGS_HOST=auto 라 Operations 를 따라갑니다 -- 새 Operations 의 Logs 를 씁니다", out)
        self.assertNotIn("쓰지 않습니다", out)                       # a856d39 ignored --ops-host

    def test_ops_host_without_an_account_changes_nothing(self):
        before = self.raw()
        rc, _, err = self.run_wiz(*NEWER, "--swap-primary", "--ops-host", "ops9.lab", lab=Lab(sddc_versions=VERSIONS))
        self.assertEqual(rc, 1)
        self.assertIn("--ops-user", err)
        self.assertEqual(self.raw(), before)

    def test_kept_operations_is_said_with_how_to_change_it(self):
        self.seed(LOGS_HOST="logs-a.lab")
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=Lab(sddc_versions=VERSIONS))
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["OPS_HOST"], v["LOGS_HOST"], v["BRCM_PRIMARY_SDDC"]), ("ops.lab", "logs-a.lab", "sddc-b.lab"))
        self.assertIn("Operations 는 그대로 ops.lab 입니다 -- 옛 주 VCF(sddc-a.lab)의 Operations 이면", err)
        self.assertIn("brcm-setup config 로 OPS_HOST·OPS_USER·OPS_PASSWORD", err)
        self.assertIn("Logs(LOGS_HOST logs-a.lab)는 마법사가 묻지 않아 그대로 둡니다", out)

    def test_interactive_asks_the_new_operations_and_hides_its_password(self):
        script = Script(texts=["y", "ops9.lab", "o9", "y", "n"], passwords=[SECRETS["NSX_PW"]])
        rc, out, err = self.run_wiz(*NEWER, script=script, interactive=True, lab=Lab(sddc_versions=VERSIONS))
        self.assertEqual(rc, 0, err)
        self.assertEqual((self.values()["OPS_HOST"], self.values()["OPS_PASSWORD"]), ("ops9.lab", SECRETS["NSX_PW"]))
        self.assertEqual(script.hidden, ["Operations 비밀번호: "])
        swap = next(n for n, p in enumerate(script.asked) if "바꿀까요" in p)
        self.assertIn("새 주 VCF 의 Operations 주소를 묻습니다", script.screens[swap])


class TestRemoveWithAdditionalVcf(Base):
    """R706r3-2: the primary -- any kind -- is not removed while an additional VCF leans on it."""

    def seed_primary(self, **more):
        self.seed(VC_HOST="vc8.lab", VC_USER="ro", VC_PASSWORD=SECRETS["OLD_PW"], FLEET_SDDC_MANAGERS="sddc-b.lab",
                  FLEET_SDDC_USER="fa", FLEET_SDDC_PASSWORD=SECRETS["SDDC_PW"], **more)

    def test_a_vsphere_or_unconfirmed_primary_stays_while_a_vcf_is_listed(self):
        for platform in ("legacy", ""):
            shutil.copy(TEMPLATE, self.env)
            self.seed_primary(BRCM_PRIMARY_PLATFORM=platform)
            before = self.raw()
            for script, interactive in ((None, False), (Script(texts=["y", "y"]), True)):
                rc, _, err = self.run_wiz("remove", "vc8.lab", "--yes", script=script, interactive=interactive)
                self.assertEqual(rc, 1, platform)
                self.assertEqual(self.raw(), before)
                self.assertIn("추가 VCF 인스턴스 sddc-b.lab 이(가) 남아 있어 주 인프라 vc8.lab 을(를) 지우지 않았습니다", err)
                self.assertIn("(주 vCenter 가 없으면 추가 VCF 가 답하지 않음)", err)
                self.assertIn("추가 VCF 를 먼저 지우고(brcm-setup infra remove sddc-b.lab)", err)
            # In that order it goes, and nothing is left that cannot be added again.
            self.assertEqual(self.run_wiz("remove", "sddc-b.lab", "--yes")[0], 0)
            self.assertEqual(self.run_wiz("remove", "vc8.lab", "--yes")[0], 0)
            self.assertEqual(self.values()["VC_HOST"], "")

    def test_additional_vcf_and_legacy_are_both_named(self):
        self.seed_primary(BRCM_PRIMARY_PLATFORM="legacy", FLEET_LEGACY_VCENTERS="vc7.lab", FLEET_LEGACY_1_USER="u",
                          FLEET_LEGACY_1_PASSWORD=SECRETS["VC2_PW"])
        rc, _, err = self.run_wiz("remove", "vc8.lab", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("레거시 vc7.lab 도 남아 있으면 그것도 먼저 지웁니다", err)
        # The VCF guidance names them too, before the primary (w02: "remove vc8" first was the way into it).
        rc, _, err = self.run_wiz(*VCF9, "--no-verify")
        self.assertEqual(rc, 1)
        self.assertIn("1. 추가 VCF sddc-b.lab · 레거시 vc7.lab 을(를) 먼저 지운 뒤", err)


class TestVvfNotSupported(Base):
    """Admin decision 2026-11-17 (3): a vSphere primary where Operations (or a Logs host) is configured turns
    them off -- commented out, never deleted -- only when shown and confirmed."""

    def seed_ops(self, **more):
        self.seed(OPS_HOST="ops.lab", OPS_USER="admin", OPS_PASSWORD=SECRETS["OLD_PW"], **more)

    def test_interactive_shows_what_goes_off_and_no_is_the_default(self):
        self.seed_ops()
        before = self.raw()
        script = Script(texts=[""])
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab"), script=script, interactive=True)
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertIn("[y/N]", script.asked[0])
        self.assertIn("OPS_HOST, OPS_USER, OPS_PASSWORD, LOGS_HOST", script.screens[0])
        self.assertIn("지우지 않고 # 로 주석 처리", script.screens[0])
        self.assertIn("VVF 는 아직 지원하지 않습니다", err)
        rc, out, err = self.run_wiz(*vs("3", "vc8.lab"), script=Script(texts=["y", "y", "n"]), interactive=True)
        self.assertEqual(rc, 0, err)
        text = self.raw().decode()
        for line in ("#OPS_HOST=ops.lab", "#OPS_USER=admin", "#LOGS_HOST=auto", "BRCM_PRIMARY_PLATFORM=legacy"):
            self.assertIn(f"\n{line}\n", text)
        self.assertIn("OPS_VERIFY_SSL=false", text)                 # settings without a host stay as they are
        TestOperationsOnly.assert_vcenter_only(self)

    def test_yes_alone_does_not_turn_operations_off_and_a_dry_run_shows_it(self):
        self.seed_ops()
        before = self.raw()
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab"), "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("--disable-ops", err)
        rc, out, _ = self.run_wiz(*vs("3", "vc8.lab"), "--disable-ops", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertEqual(self.raw(), before)
        self.assertIn("OPS_HOST: ops.lab -> (주석 처리 -- 줄과 값은 남음)", out)
        self.assertIn(f"OPS_PASSWORD: (설정됨, {len(SECRETS['OLD_PW'])}자) -> (주석 처리", out)

    def test_a_logs_host_alone_is_asked_about_too(self):
        self.seed(LOGS_HOST="logs.lab", NSX_HOST="nsx.lab", NSX_USER="n", NSX_PASSWORD=SECRETS["NSX_PW"])
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab"))
        self.assertEqual(rc, 1)
        self.assertIn("LOGS_HOST logs.lab가 있는 곳에", err)
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab"), "--disable-ops")
        self.assertEqual(rc, 0, err)
        self.assertIn(b"\n#LOGS_HOST=logs.lab\n", self.raw())
        self.assertIn(b"\n#NSX_HOST=nsx.lab\n", self.raw())
        TestOperationsOnly.assert_vcenter_only(self)

    def test_a_vcf_registered_later_writes_its_operations_where_the_comment_was(self):
        self.seed_ops()
        self.assertEqual(self.run_wiz(*vs("3", "vc8.lab"), "--disable-ops")[0], 0)
        self.assertEqual(self.run_wiz("remove", "vc8.lab", "--yes")[0], 0)
        self.assertEqual(self.run_wiz(*VCF9, "--no-verify")[0], 0)
        lines = self.raw().decode().splitlines()
        self.assertEqual([ln for ln in lines if ln.lstrip("#").startswith("OPS_HOST=")], ["OPS_HOST=ops.lab"])
        self.assertEqual([ln for ln in lines if ln.lstrip("#").startswith("LOGS_HOST=")], ["LOGS_HOST=auto"])
        self.assertEqual(self.values()["OPS_USER"], "ops-ro")


class TestRound3Small(Round3):
    def test_r5_no_vcenter_login_when_the_swap_could_not_happen_anyway(self):
        # R706r3-5 (v18): an unrecorded primary and no BRCM_PRIMARY_SDDC -- its vCenter was signed in to first.
        self.seed(BRCM_PRIMARY_VERSION="", BRCM_PRIMARY_SDDC="")
        lab = Lab(sddc_versions=VERSIONS)
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=lab)
        self.assertEqual(rc, 0, err)
        self.assertFalse([s for s in lab.seen if s[1] == "vc-m01.lab"])
        self.assertIn("종류가 기록되지 않아(BRCM_PRIMARY_VERSION) 비교하지 않습니다 -- 지금 주 VCF 의 SDDC Manager 가 기록되어 있지 않아", out)

    def test_v01_no_discover_reads_no_version(self):
        env = wiz.EnvFile(self.env)
        env.set("BRCM_PRIMARY_VERSION", "")
        seen = []
        args = wiz.parser().parse_args(["add", "--no-discover"])
        gen, why = wiz.primary_generation(env, wiz.Asker(wiz.IO(out=io.StringIO()), args),
                                          httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(500)))
        self.assertEqual((gen, seen), (None, []))
        self.assertIn("--no-discover", why)

    def test_v02_v16_a_management_vcenter_of_another_release_is_no_swap(self):
        # SDDC Manager says 9.x but its management vCenter 8.0 (VCF 5): the type does not match either way.
        lab = Lab(sddc_versions=VERSIONS, mgmt_versions={"sddc-b.lab": "8.0.3"})
        rc, out, _ = self.run_wiz(*NEWER, "--swap-primary", lab=lab)
        self.assertEqual(rc, 0)
        self.assertEqual(self.primary(), self.OLD)
        self.assertIn("vCenter 8.0.3)이 고른 VCF 9.x 와 맞지 않습니다", out)
        self.assertEqual(wiz.found_generations(wiz.Found(sddc_version="9.0.1", vcenter_version="8.0.3")), [9, 5])

    def test_v04_an_unknown_old_type_leaves_no_stale_version_behind(self):
        # A hand-made VCF 4 primary (vCenter 7.0, no kind of its own) and a FLEET_SDDC_1_VERSION left from before.
        self.seed(BRCM_PRIMARY_VERSION="", FLEET_SDDC_1_VERSION="vcf-9")
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", lab=Lab(sddc_versions=VERSIONS,
                                                                       vc_versions={"vc-m01.lab": "7.0.3"}))
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["BRCM_PRIMARY_SDDC"], v["FLEET_SDDC_MANAGERS"]), ("sddc-b.lab", "sddc-a.lab"))
        self.assertNotIn("FLEET_SDDC_1_VERSION", v)

    def test_v05_a_differing_vc_host_is_used_on_a_swap(self):
        rc, out, err = self.run_wiz(*NEWER, "--swap-primary", "--vc-host", "vc-other.lab", lab=Lab(sddc_versions=VERSIONS))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.values()["VC_HOST"], "vc-other.lab")
        self.assertIn("--vc-host 가 SDDC Manager 가 알려 준 vc-b01.lab 와 다릅니다", err)

    def test_v13_a_vsphere_primary_leaves_no_old_sddc_manager(self):
        shutil.copy(TEMPLATE, self.env)
        self.seed(BRCM_PRIMARY_SDDC="sddc-old.lab")
        self.assertEqual(self.run_wiz(*vs("3", "vc8.lab"))[0], 0)
        self.assertNotIn("BRCM_PRIMARY_SDDC", self.values())

    def test_s13_a_vsphere_primary_is_never_swapped_even_if_asked_directly(self):
        # add_vcf no longer reaches swap_plan with a vSphere primary (VVF is not supported), so its own family
        # guard is held here: a later caller must not swap a vSphere out of VC_HOST.
        self.seed(BRCM_PRIMARY_PLATFORM="legacy")
        env = wiz.EnvFile(self.env)
        args = wiz.parser().parse_args(["add", "--swap-primary"])
        found = wiz.Found(vcenter="vc-b01.lab", domain="m01", sddc_version="9.0.1", vcenter_version="9.0.1")
        plan = wiz.swap_plan(env, wiz.BY_KEY["vcf-9"], "sddc-b.lab", found, wiz.Asker(wiz.IO(out=io.StringIO()), args),
                             httpx.MockTransport(lambda r: httpx.Response(500)), "u", SECRETS["SDDC_PW"])
        self.assertEqual((plan.newer, plan.why), (False, ""))

    def test_v20_duplicates_compare_values_not_spelling(self):
        self.append("VC_HOST=vc-m01.lab\nVC_HOST='vc-m01.lab'\n")
        self.assertEqual(wiz.duplicates(wiz.EnvFile(self.env)), [])
        self.append("VC_HOST=other.lab\n")
        self.assertEqual(wiz.duplicates(wiz.EnvFile(self.env)), ["VC_HOST"])


# ---------------------------------------------------------------- the file and the secrets
class TestFileAndSecrets(Base):
    ADD = vs("3", "vc8.lab")

    def test_mode_and_owner_are_kept_and_others_lose_access(self):
        for mode, want in ((0o600, 0o600), (0o640, 0o640), (0o644, 0o640)):
            shutil.copy(TEMPLATE, self.env)
            os.chmod(self.env, mode)
            st = os.stat(self.env)
            self.assertEqual(self.run_wiz(*self.ADD)[0], 0)
            after = os.stat(self.env)
            self.assertEqual(stat.S_IMODE(after.st_mode), want)
            self.assertEqual((after.st_uid, after.st_gid), (st.st_uid, st.st_gid))
            self.assertNotEqual(after.st_ino, st.st_ino)
        self.assertEqual([f for f in os.listdir(self.dir) if f != "brcm-mcp.env"], [])

    def test_the_owner_is_given_back_when_it_is_not_ours(self):
        # Root writes a root:brcm-mcp file: the copy is handed to that owner before the rename (mutation M07).
        st = os.stat(self.env)
        with mock.patch("os.getuid", return_value=st.st_uid + 1), mock.patch("os.chown", wraps=os.chown) as chown:
            self.assertEqual(self.run_wiz(*self.ADD)[0], 0)
        self.assertEqual([c.args[1:] for c in chown.call_args_list], [(st.st_uid, st.st_gid)])
        self.assertTrue(os.path.basename(chown.call_args.args[0]).startswith(".brcm-mcp.env."))

    def test_a_file_changed_meanwhile_is_not_overwritten(self):
        env = wiz.EnvFile(self.env)
        env.set("VC_HOST", "vc8.lab")
        self.append("# someone else\n")
        with self.assertRaises(RuntimeError):
            env.save()
        self.assertTrue(self.raw().endswith(b"# someone else\n"))
        self.assertEqual([f for f in os.listdir(self.dir) if f != "brcm-mcp.env"], [])

    def test_quoted_values_read_back_verbatim_by_the_gateway(self):
        from brcm_mcp.server import parse_env_value
        for value in list(SECRETS.values()) + ["a'b", "x y #z", "$1`\\", "DOM\\user", "tab\tin", "end\\"]:
            for key in ("VC_PASSWORD", "VC_USER"):
                text = wiz.encode(key, value)
                self.assertEqual(wiz.parse_value(text), value)
                self.assertEqual(parse_env_value(text), value)
        # Unquoted, as a hand-edited file has them (mutation M13): the backslash escapes the next character.
        for raw in ("DOM\\\\ro", "a\\ b", "x\\#y"):
            self.assertEqual(wiz.parse_value(raw), parse_env_value(raw))
        self.append("VC_USER=DOM\\\\ro\n")
        self.assertEqual(wiz.EnvFile(self.env).current("VC_USER"), "DOM\\ro")

    def test_characters_that_break_a_line_are_refused_and_kept(self):
        # R706-6: \x0b \x0c \x85   split a value under splitlines(); a password typed with one is refused,
        # and one already in the file survives another edit.
        for pw in ("vt\x0bin", "ff\x0cin", "nel\x85in", "ls in", "cr\rin"):
            with mock.patch.dict(os.environ, {"PWX": pw}):
                rc, _, err = self.run_wiz(*vs("3", "vc8.lab", "PWX"))
            self.assertEqual(rc, 1)
            self.assertIn("제어 문자", err)
        self.seed(VC_HOST="vc8.lab", VC_PASSWORD="keep\x0cme", VC_USER="ro")
        self.run_wiz(*vs("4", "vc7.lab", "VC2_PW"))
        self.assertEqual(wiz.EnvFile(self.env).current("VC_PASSWORD"), "keep\x0cme")
        with self.gateway_env():
            self.assertEqual(os.environ["VC_PASSWORD"], "keep\x0cme")

    def test_one_definition_per_key_even_spaced(self):
        # R706-7: "VC_HOST = old" and an indented line are definitions systemd and the gateway both read.
        self.append("VC_USER = old\nLOGS_HOST=auto\n  NSX_HOST=nsx-old.lab\n")
        self.run_wiz(*self.ADD)
        with open(self.env, encoding="utf-8") as handle:
            lines = handle.readlines()
        self.assertEqual([ln for ln in lines if ln.lstrip().startswith("VC_USER")], ["VC_USER=ro@vsphere.local\n"])
        self.assertEqual([ln for ln in lines if ln.lstrip().startswith("LOGS_HOST")], ["LOGS_HOST=\n"])
        self.assertEqual([ln for ln in lines if ln.lstrip().startswith("NSX_HOST")], ["NSX_HOST=\n"])
        with self.gateway_env():
            self.assertEqual((os.environ["NSX_HOST"], os.environ["VC_USER"]), ("", "ro@vsphere.local"))
        # A spaced OPS_HOST is an Operations too (the gateway loads it) -- but no primary: no vCenter (R706r2-2).
        shutil.copy(TEMPLATE, self.env)
        self.append("OPS_HOST = ops-old.lab\n")
        env = wiz.EnvFile(self.env)
        self.assertEqual((wiz.ops(env, "HOST"), wiz.primary_family(env)), ("ops-old.lab", None))

    def test_an_api_alias_is_the_operations_the_gateway_loads(self):
        # R706-7 (c17): API_HOST is read before OPS_HOST (fleet._ops_env). The wizard said "Operations off"
        # while it kept loading. It is an Operations, not a primary (R706r2-2: the vSphere then went into a
        # legacy place with no mounted vCenter): the vSphere becomes the primary and Operations is kept.
        self.append("API_HOST=ops-old.lab\nAPI_USER=x\nAPI_PASSWORD=yyyyyyyy\n")
        rc, out, _ = self.run_wiz("list")
        self.assertIn("Operations(ops-old.lab)만 있고 주 vCenter(VC_HOST)가 없습니다", out)
        rc, out, err = self.run_wiz(*self.ADD)
        self.assertEqual(rc, 1)                                   # VVF is not supported: asked, not kept
        self.assertIn("Operations(ops-old.lab)가 이미 있습니다", out)
        rc, out, _ = self.run_wiz(*self.ADD, "--disable-ops")
        self.assertEqual(rc, 0)
        v = self.values()
        self.assertEqual((v["VC_HOST"], v["BRCM_PRIMARY_PLATFORM"]), ("vc8.lab", "legacy"))
        self.assertNotIn("API_HOST", v)
        self.assertNotIn("FLEET_LEGACY_VCENTERS", v)
        with self.gateway_env():
            self.assertEqual(os.environ["VC_HOST"], "vc8.lab")      # a vCenter the gateway mounts
            self.assertNotIn("API_HOST", os.environ)                # and no Operations beside it
        self.append("API_HOST=ops-old.lab\nAPI_USER=x\nAPI_PASSWORD=yyyyyyyy\n")
        env = wiz.EnvFile(self.env)
        wiz._set_ops(env, wiz.IO(out=io.StringIO()), "ops.lab", "u", "p" * 9)
        self.assertEqual([k for k, v in env.changes.items() if v is None], ["API_HOST", "API_USER", "API_PASSWORD"])

    def test_hosts_in_the_file_are_shown_only_as_hosts(self):
        # R706-1 (c05): login URLs already in the lists, VC_HOST and OPS_HOST came back on the screen.
        login = f"https://root:{SECRETS['URL_PW']}@vcold.lab/"
        self.seed(VC_HOST="vc8.lab", VC_USER="ro", VC_PASSWORD=SECRETS["OLD_PW"], BRCM_PRIMARY_PLATFORM="legacy",
                  FLEET_LEGACY_VCENTERS=login, FLEET_SDDC_MANAGERS=f"https://admin:{SECRETS['URL_PW']}@sddc-z.lab")
        for argv in (vs("4", "vc7.lab", "VC2_PW", "ro", "--dry-run"), vs("4", "vc7.lab", "VC2_PW"), ("list",),
                     ("remove", "vc7.lab", "--yes", "--dry-run"), ("remove", "(자리 1)", "--yes", "--dry-run")):
            rc, out, err = self.run_wiz(*argv)
            self.assertNotIn("vcold", out + err)
            self.assertNotIn("sddc-z", out + err)
        self.assertIn("(자리 1: 호스트 아님)", self.outputs[0])
        self.seed(VC_HOST=f"https://u:{SECRETS['URL_PW']}@vc8.lab", OPS_HOST=f"admin:{SECRETS['URL_PW']}@ops.lab")
        rc, out, _ = self.run_wiz("list")
        self.assertEqual(out.count(wiz.NOT_A_HOST), 2)
        self.seed(OPS_HOST="")
        rc, out, err = self.run_wiz(*VCF9)
        self.assertEqual(rc, 1)                                   # a VC_HOST that is no host is not moved
        self.assertIn("VC_HOST 가 호스트 이름이 아닙니다", err)

    def test_a_password_on_the_command_line_is_refused_unrepeated(self):
        for arg in (f"--vc-password={SECRETS['VC_PW']}", "--vc-password", "--vc-pass", "--sso-passwd"):
            argv = ["--env", self.env, "add", arg, SECRETS["VC_PW"]]
            with self.assertRaises(SystemExit) as cm, mock.patch("sys.stderr", new=io.StringIO()) as err:
                wiz.main(argv, io=wiz.IO())
            # The guard's own words, not argparse's (mutation M11).
            self.assertIn("명령줄로 받지 않습니다", str(cm.exception.code))
            self.assertNotIn(SECRETS["VC_PW"], str(cm.exception.code) + err.getvalue())
        # R706-5: argparse quotes what it rejects ("--yes: ignored explicit argument '<pw>'").
        for argv in (["add", f"--vc-pasword={SECRETS['VC_PW']}"], ["add", f"--yes={SECRETS['VC_PW']}"],
                     ["remove", "x", f"--dry-run={SECRETS['VC_PW']}"], ["add", "--type"], [SECRETS["VC_PW"]], ["remove"]):
            with self.assertRaises(SystemExit) as cm, mock.patch("sys.stderr", new=io.StringIO()) as err:
                wiz.main(["--env", self.env, *argv], io=wiz.IO())
            self.assertEqual(cm.exception.code, 2)
            self.assertNotIn(SECRETS["VC_PW"], err.getvalue())
            self.assertIn("입력한 값은 표시하지 않습니다", err.getvalue())

    def test_password_from_a_missing_or_bad_variable(self):
        rc, _, err = self.run_wiz(*vs("3", "vc8.lab", "NO_SUCH_VAR"))
        self.assertEqual(rc, 1)
        self.assertNotIn("NO_SUCH_VAR", err)
        rc, _, err = self.run_wiz("add", "--type", "3", "--vc-host", "vc8.lab", "--vc-user", "ro")
        self.assertEqual(rc, 1)
        self.assertIn("read -rs", err)

    def test_network_errors_are_warnings_with_the_password_masked(self):
        # Plain and URL-encoded (mutation M01 dropped the encoded forms).
        rc, out, err = self.run_wiz(*vs("3", "vc8.lab")[:-1], lab=Lab(raise_with=SECRETS["VC_PW"]))
        self.assertEqual(rc, 0)
        self.assertEqual(self.values()["VC_HOST"], "vc8.lab")
        self.assertIn("버전을 읽지 못했습니다(ConnectError", err)
        self.assertEqual(err.count("****"), 2)
        shutil.copy(TEMPLATE, self.env)
        rc, _, err = self.run_wiz(*VCF9, "--vc-host", "vc.lab", lab=Lab(raise_with=SECRETS["SDDC_PW"]))
        self.assertEqual(rc, 0)
        self.assertIn("****", err)

    def test_tokens_are_secrets(self):
        # Mutation M21: MCP_API_TOKEN read as an ordinary value would be printed by --dry-run.
        self.assertTrue(wiz.is_secret("MCP_API_TOKEN") and wiz.is_secret("VKS_SUPERVISOR_PASSWORD"))
        env = wiz.EnvFile(self.env)
        env.set("MCP_API_TOKEN", "tok-abcdefghijklmnop")
        self.assertIn("MCP_API_TOKEN: @TOKEN@ -> (설정됨, 20자)", "\n".join(env.describe()).replace("(설정됨, 7자)", "@TOKEN@"))
        self.assertNotIn("tok-abcdefghijklmnop", "\n".join(env.describe()))

    def test_end_of_input_and_ctrl_c_end_cleanly(self):
        # R706-12: EOF at a question was a traceback.
        before = self.raw()
        rc, _, err = self.run_wiz("add", script=Script(texts=["3", "vc8.lab", "ro"]), interactive=True)
        self.assertEqual(rc, wiz.INTERRUPTED)
        self.assertIn("아무것도 바꾸지 않았습니다", err)
        self.assertEqual(self.raw(), before)
        with mock.patch("os.replace", side_effect=KeyboardInterrupt):
            rc, _, err = self.run_wiz(*self.ADD)
        self.assertEqual(rc, wiz.INTERRUPTED)
        self.assertEqual(self.raw(), before)
        self.assertEqual([f for f in os.listdir(self.dir) if f != "brcm-mcp.env"], [])

    def test_every_run_kept_every_secret_out(self):
        self.run_wiz(*self.ADD)
        self.run_wiz("list")
        self.assertTrue(all(self.outputs))

    def test_the_versions_follow_the_gateways_vcf_generation(self):
        try:
            from brcm_mcp.infra import VCF_GENERATION
        except Exception as exc:  # noqa: BLE001 - the gateway's optional deps are absent
            self.skipTest(f"brcm_mcp.infra: {exc}")
        for kind in wiz.KINDS:
            if kind.vcf:
                self.assertEqual(VCF_GENERATION[kind.vcenter_major], kind.sddc_major)


class AppLab:
    """An Avi Controller and an Operations for Networks platform: sign-ins only (the wizard calls nothing else)."""

    def __init__(self, status=200):
        self.status, self.calls = status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}") if request.content else {}
        self.calls.append((request.method, request.url.host, request.url.path, body))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "no"})
        if request.url.path == "/login":
            return httpx.Response(200, json={"version": {"Version": "32.1.3"}})
        if request.url.path == "/api/ni/auth/token":
            return httpx.Response(200, json={"token": "tok", "expiry": 1})
        if request.url.path == "/api/virtualservice":
            if request.headers.get("X-Avi-Tenant") == "nope":
                return httpx.Response(403, json={"error": "no tenant"})
            return httpx.Response(200, json={"count": 0, "results": []})
        return httpx.Response(404)


# The public release ships no Operations for Networks server (#916): its NI cases cannot pass there.
_NI_HERE = os.path.isdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "servers", "ni-mcp"))
_needs_ni = unittest.skipUnless(_NI_HERE, "servers/ni-mcp is not in this tree")


class AccountLab(Lab):
    """The lab with an Operations and an NSX that take only the accounts given ({host: (user, password)})."""

    def __init__(self, takes, vc_status=0, source=None, **kw):
        super().__init__(**{"vc_versions": {"vc-m01.lab": "9.0.1.0"}, **kw})
        self.takes, self.vc_status, self.source, self.tried = takes, vc_status, source, []

    def __call__(self, request):
        host, path = request.url.host, request.url.path
        if path == "/suite-api/api/auth/token/release":
            return httpx.Response(200)
        if path == "/suite-api/api/auth/token/acquire":
            body = json.loads(request.content)
            got = (body["username"], body["password"])
            self.tried.append((host, got[0]))
            if self.source is not None and body.get("authSource", "") != self.source:
                return httpx.Response(401)
            return httpx.Response(200, json={"token": "t"}) if got == self.takes.get(host) else httpx.Response(401)
        if path == "/api/v1/node/version":
            got = tuple(base64.b64decode(request.headers["authorization"].split()[1]).decode().split(":", 1))
            self.tried.append((host, got[0]))
            return httpx.Response(200, json={}) if got == self.takes.get(host) else httpx.Response(403)
        if self.vc_status and path == "/api/session" and request.method == "POST":
            self.tried.append((host, "vc"))
            return httpx.Response(self.vc_status)
        return super().__call__(request)


class TestVcfAccountsAreTriedBeforeSaving(Base):
    """v1.1 on a new VM (12-29): a VCF was saved with an NSX password NSX refused, and nothing said so."""
    OPS = ("ops-ro", SECRETS["OPS_PW"])
    SSO = ("ro@vsphere.local", SECRETS["SSO_PW"])
    OWN = ("admin", SECRETS["NSX_PW"])

    def estate(self, ops=OPS, nsx=SSO, **kw):
        return AccountLab({"ops.lab": ops, "nsx-m01.lab": nsx}, **kw)

    def refused_and_unchanged(self, lab, *argv):
        before = self.raw()
        rc, _, err = self.run_wiz(*VCF9, *argv, lab=lab)
        self.assertEqual(rc, 1)
        self.assertEqual(self.raw(), before)
        self.assertIn("아무것도 바꾸지 않았습니다", err)
        return err

    def test_all_three_are_signed_in_to_once_and_said(self):
        lab = self.estate()
        rc, out, err = self.run_wiz(*VCF9, lab=lab)
        self.assertEqual(rc, 0, err)
        self.assertIn("확인: VCF Operations ops.lab 로그인", out)
        self.assertIn("확인: NSX nsx-m01.lab 로그인", out)
        self.assertIn("VCF 9.x 와 맞습니다", out)
        self.assertEqual(lab.tried, [("ops.lab", "ops-ro"), ("nsx-m01.lab", "ro@vsphere.local")])
        self.assertEqual(lab.logins.count(self.SSO), 1)

    def test_a_refused_operations_or_vcenter_saves_nothing(self):
        err = self.refused_and_unchanged(self.estate(ops=("x", "y")))
        self.assertIn("VCF Operations ops.lab 이(가) 계정 ops-ro 을(를) 거절했습니다(HTTP 401)", err)
        lab = self.estate(vc_status=401)
        err = self.refused_and_unchanged(lab)
        self.assertIn("vCenter vc-m01.lab 이(가) 계정 ro@vsphere.local 을(를) 거절했습니다(HTTP 401)", err)
        self.assertNotIn(("nsx-m01.lab", "ro@vsphere.local"), lab.tried)      # not one more attempt after the answer is known

    def test_an_nsx_that_refuses_the_sso_account_names_its_own_flags(self):
        lab = self.estate(nsx=self.OWN)
        err = self.refused_and_unchanged(lab)
        self.assertIn("NSX nsx-m01.lab 이(가) 계정 ro@vsphere.local 을(를) 거절했습니다(HTTP 403)", err)
        self.assertIn("--nsx-user", err)
        self.assertEqual([t for t in lab.tried if t[0] == "nsx-m01.lab"], [("nsx-m01.lab", "ro@vsphere.local")])

    def test_vcf9_takes_an_nsx_account_of_its_own(self):
        lab = self.estate(nsx=self.OWN)
        rc, _, err = self.run_wiz(*VCF9, "--nsx-user", "admin", "--nsx-password-env", "NSX_PW", lab=lab)
        self.assertEqual(rc, 0, err)
        v = self.values()
        self.assertEqual((v["NSX_USER"], v["NSX_PASSWORD"], v["VC_USER"], v["VC_PASSWORD"]), self.OWN + self.SSO)
        self.assertEqual([t for t in lab.tried if t[0] == "nsx-m01.lab"], [("nsx-m01.lab", "admin")])

    def script(self, *texts, nsx_pw=()):
        return Script(texts=["1", "sddc-a.lab", "ops.lab", "ops-ro", "admin@local", "ro@vsphere.local", *texts],
                      passwords=[SECRETS["OPS_PW"], SECRETS["SDDC_PW"], SECRETS["SSO_PW"], *nsx_pw])

    def test_interactively_the_nsx_account_is_asked_once_the_sso_one_is_refused(self):
        lab = self.estate(nsx=self.OWN)
        script = self.script("admin", "", "n", nsx_pw=[SECRETS["NSX_PW"]])
        rc, out, _ = self.run_wiz("add", script=script, interactive=True, lab=lab)
        self.assertEqual(rc, 0, out)
        v = self.values()
        self.assertEqual((v["NSX_USER"], v["NSX_PASSWORD"], v["VC_USER"]), (*self.OWN, "ro@vsphere.local"))
        self.assertEqual([t[1] for t in lab.tried if t[0] == "nsx-m01.lab"], ["ro@vsphere.local", "admin"])

    def test_interactively_a_second_refusal_is_saved_only_when_said_so(self):
        for answer, rc_want in (("n", 1), ("", 1), ("y", 0)):
            with self.subTest(answer=answer):
                shutil.copy(TEMPLATE, self.env)
                before = self.raw()
                script = self.script("admin", answer, "", "n", nsx_pw=["wrong-one"])
                rc, _, _ = self.run_wiz("add", script=script, interactive=True, lab=self.estate(nsx=self.OWN))
                self.assertEqual(rc, rc_want)
                self.assertEqual(self.raw() == before, rc_want == 1)

    def test_a_product_that_is_down_is_a_warning_and_no_verify_asks_nobody(self):
        class Down(AccountLab):
            def __call__(self, request):
                if request.url.host in ("ops.lab", "nsx-m01.lab"):
                    raise httpx.ConnectError("no route", request=request)
                return super().__call__(request)
        rc, _, err = self.run_wiz(*VCF9, lab=Down({}))
        self.assertEqual(rc, 0)
        self.assertIn("VCF Operations ops.lab 의 로그인을 확인하지 못했습니다", err)
        self.assertIn("NSX nsx-m01.lab 의 로그인을 확인하지 못했습니다", err)
        self.assertEqual(self.values()["NSX_HOST"], "nsx-m01.lab")
        shutil.copy(TEMPLATE, self.env)
        lab = self.estate(ops=("x", "y"), nsx=self.OWN)
        self.assertEqual(self.run_wiz(*VCF9, "--no-verify", lab=lab)[0], 0)
        self.assertEqual(lab.tried, [])

    def test_an_operations_account_of_a_directory_is_tried_with_its_source(self):
        # QA of #1265: the template names OPS_AUTH_SOURCE, API_AUTH_SOURCE is read first; without it a good AD account was refused.
        for key in ("OPS_AUTH_SOURCE", "API_AUTH_SOURCE"):
            with self.subTest(key=key):
                shutil.copy(TEMPLATE, self.env)
                self.seed(**{key: "AD"})
                rc, _, err = self.run_wiz(*VCF9, lab=self.estate(source="AD"))
                self.assertEqual(rc, 0, err)
        shutil.copy(TEMPLATE, self.env)
        self.assertIn("OPS_AUTH_SOURCE", self.refused_and_unchanged(self.estate(source="AD")))

    def test_each_product_is_reached_with_its_own_tls_settings(self):
        for seed, ops_, nsx in (({}, False, False), ({"OPS_VERIFY_SSL": "true"}, True, False), ({"NSX_VERIFY_SSL": "true"}, False, True),
                                ({"OPS_VERIFY_SSL": "", "NSX_VERIFY_SSL": ""}, True, True),
                                ({"API_VERIFY_SSL": "false", "OPS_VERIFY_SSL": "true"}, False, False),
                                ({"API_VERIFY_SSL": "true"}, True, False)):
            with self.subTest(seed=seed):
                shutil.copy(TEMPLATE, self.env)
                self.seed(**seed)
                env = wiz.EnvFile(self.env)
                self.assertEqual((bool(wiz._tls_for(env, "ops")), bool(wiz._tls_for(env, "nsx"))), (ops_, nsx))

    def test_a_dry_run_signs_in_to_nothing(self):
        lab = self.estate(ops=("x", "y"), nsx=self.OWN)
        self.assertEqual(self.run_wiz(*VCF9, "--dry-run", lab=lab)[0], 0)
        self.assertEqual((lab.tried, lab.seen), ([], []))
        for argv in (("--type", "3", "--vc-host", "vc8.lab", "--vc-user", "ro", "--vc-password-env", "VC_PW"), VCF9[1:] + ("--vc-host", "vc-m01.lab")):
            lab = self.estate(vc_status=401)
            self.assertEqual(self.run_wiz("add", *argv, "--dry-run", lab=lab)[0], 0)
            self.assertEqual((lab.tried, lab.seen), ([], []))

    def test_a_vcenter_403_is_a_refusal_too(self):
        self.assertIn("HTTP 403", self.refused_and_unchanged(self.estate(vc_status=403)))

    def test_half_an_nsx_account_stops_before_anything_is_tried(self):
        for half in (("--nsx-user", "admin"), ("--nsx-password-env", "NSX_PW")):
            lab = self.estate(nsx=self.OWN)
            before = self.raw()
            rc, _, err = self.run_wiz(*VCF9, *half, lab=lab)
            self.assertEqual((rc, lab.tried), (1, []))
            self.assertIn("함께 주세요", err)
            self.assertEqual(self.raw(), before)

    def test_vcf5_with_a_refused_nsx_is_not_offered_the_sso_way(self):
        vcf5 = ("add", "--type", "2", "--ops-host", "ops.lab", "--ops-user", "ops-ro", "--ops-password-env", "OPS_PW", "--sddc-host",
                "sddc-a.lab", "--sddc-user", "a", "--sddc-password-env", "SDDC_PW", "--vc-user", "ro", "--vc-password-env", "VC_PW")
        before = self.raw()
        rc, _, err = self.run_wiz(*vcf5, lab=self.estate(nsx=self.OWN, sddc_version="5.2.0.0-1"))
        self.assertEqual(rc, 1)
        self.assertIn("NSX nsx-m01.lab", err)
        self.assertNotIn("SSO", err)
        self.assertEqual(self.raw(), before)

    def test_a_swap_tries_the_new_vcfs_accounts_and_its_operations(self):
        newer = tuple(x for x in NEWER if x != "--no-verify") + ("--swap-primary",)
        more = ("--ops-host", "ops-b.lab", "--ops-user", "ops-ro", "--ops-password-env", "OPS_PW")
        sso = ("sso9@vsphere.local", SECRETS["SSO_PW"])
        versions = {"sddc_versions": VERSIONS, "vc_versions": {"vc-b01.lab": "9.0.1.0", "vc-m01.lab": "8.0.3.00400"}}

        def lab(ops=self.OPS, nsx=sso):
            return AccountLab({"ops-b.lab": ops, "nsx-m01.lab": nsx}, **versions)
        self.assertEqual(self.run_wiz(*VCF5_PRIMARY, lab=Lab(sddc_versions=VERSIONS))[0], 0)
        before = self.raw()
        for refusing, said in ((lab(ops=("x", "y")), "VCF Operations ops-b.lab"), (lab(nsx=self.OWN), "NSX nsx-m01.lab")):
            with self.subTest(said=said):
                rc, _, err = self.run_wiz(*newer, *more, lab=refusing)
                self.assertEqual(rc, 1)
                self.assertIn(said, err)
                self.assertEqual(self.raw(), before)
        good = lab()
        self.assertEqual(self.run_wiz(*newer, *more, lab=good)[0], 0)
        self.assertEqual(good.tried, [("ops-b.lab", "ops-ro"), ("nsx-m01.lab", "sso9@vsphere.local")])
        self.assertEqual(self.values()["OPS_HOST"], "ops-b.lab")

    def test_a_refused_vsphere_is_not_saved_either(self):
        before = self.raw()
        rc, _, err = self.run_wiz("add", "--type", "3", "--vc-host", "vc8.lab", "--vc-user", "ro", "--vc-password-env", "VC_PW",
                                  lab=AccountLab({}, vc_status=401))
        self.assertEqual(rc, 1)
        self.assertIn("vCenter vc8.lab", err)
        self.assertEqual(self.raw(), before)


class TestAviAndNi(Base):
    """brcm-setup infra add --type 5|6 (admin 12-01): Avi and Operations for Networks registered like a VCF --
    answers asked, password hidden, the sign-in tried before anything is written."""

    def test_avi_interactive_signs_in_first_and_writes_a_password_the_gateway_reads_back(self):
        lab = AppLab()
        script = Script(texts=["5", "ks-avi.lab", "ro-user", "", "false", "y", "n"], passwords=[SECRETS["AVI_PW"]])
        rc, out, _ = self.run_wiz("add", lab=lab, script=script, interactive=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("확인: Avi 32.1.3", out)
        self.assertIn("avi_query", out)
        self.assertEqual([c[:3] for c in lab.calls], [("POST", "ks-avi.lab", "/login"), ("GET", "ks-avi.lab", "/api/virtualservice")])
        v = self.values()
        self.assertEqual((v["AVI_HOST"], v["AVI_USER"], v["AVI_TENANT"], v["AVI_VERIFY_SSL"]),
                         ("ks-avi.lab", "ro-user", "admin", "false"))
        with self.gateway_env():
            self.assertEqual(os.environ["AVI_PASSWORD"], SECRETS["AVI_PW"])      # quoted so systemd reads it verbatim

    def test_a_product_the_tree_lacks_is_not_offered_and_not_registered(self):
        # #916 review P2-1: the public release ships no Operations for Networks server; registering it failed later.
        from unittest import mock
        before = self.raw()
        with mock.patch.object(wiz, "installed", lambda p: p.key != "ni"):
            rc, _, err = self.run_wiz("add", "--type", "6", "--ni-host", "ks-ni.lab", "--ni-user", "auditor",
                                      "--ni-password-env", "NI_PW", "--yes", "--no-restart", lab=AppLab())
            self.assertEqual(rc, 1)
            self.assertIn("서버가 이 배포에 들어 있지 않습니다", err)
            self.assertEqual(self.raw(), before)
            script = Script(texts=["5", "ks-avi.lab", "ro-user", "", "false", "y", "n"], passwords=[SECRETS["AVI_PW"]])
            rc, out, _ = self.run_wiz("add", lab=AppLab(), script=script, interactive=True)
            self.assertNotIn("6. VCF Operations for Networks", out)
            self.assertIn("5. Avi Load Balancer", out)

    def test_a_refused_sign_in_writes_nothing(self):
        before = self.raw()
        rc, _, err = self.run_wiz("add", "--type", "avi", "--avi-host", "ks-avi.lab", "--avi-user", "ro",
                                  "--avi-password-env", "AVI_PW", "--avi-verify-ssl", "false", "--yes", "--no-restart",
                                  lab=AppLab(status=401))
        self.assertEqual(rc, 1)
        self.assertIn("HTTP 401", err)
        self.assertIn("아무것도 바꾸지 않았습니다", err)
        self.assertEqual(self.raw(), before)

    @_needs_ni
    def test_ni_ldap_non_interactive_sends_the_domain_and_saves(self):
        lab = AppLab()
        rc, out, _ = self.run_wiz("add", "--type", "6", "--ni-host", "ks-ni.lab", "--ni-user", "auditor",
                                  "--ni-password-env", "NI_PW", "--ni-domain-type", "ldap", "--ni-domain-value", "corp.local",
                                  "--ni-verify-ssl", "false", "--yes", "--no-restart", lab=lab)
        self.assertEqual(rc, 0, out)
        self.assertEqual(lab.calls[0][2], "/api/ni/auth/token")
        self.assertEqual(lab.calls[0][3]["domain"], {"domain_type": "LDAP", "value": "corp.local"})
        v = self.values()
        self.assertEqual((v["NI_HOST"], v["NI_DOMAIN_TYPE"], v["NI_DOMAIN_VALUE"]), ("ks-ni.lab", "LDAP", "corp.local"))
        with self.gateway_env():
            self.assertEqual(os.environ["NI_PASSWORD"], SECRETS["NI_PW"])

    @_needs_ni
    def test_the_instructions_file_it_names_is_the_one_for_what_is_registered_and_is_there(self):
        # It named docs/AGENT-INSTRUCTIONS.md and release/public/..., neither of them in the public release (QA of #1264).
        root = os.path.join(os.path.dirname(os.path.abspath(wiz.__file__)), "..", "..")
        avi = ("--type", "5", "--avi-host", "ks-avi.lab", "--avi-user", "ro", "--avi-password-env", "AVI_PW")
        ni = ("--type", "6", "--ni-host", "ks-ni.lab", "--ni-user", "auditor", "--ni-password-env", "NI_PW")
        before = self.raw()
        for steps, want in (((avi,), "avi"), ((ni,), "ni"), ((avi, ni), "avi-ni"), ((ni, avi), "avi-ni")):
            with self.subTest(want=want, first=steps[0][1]):
                with open(self.env, "wb") as fh:
                    fh.write(before)
                for step in steps:
                    rc, out, err = self.run_wiz("add", *step, "--yes", "--no-restart", lab=AppLab())
                    self.assertEqual(rc, 0, out + err)
                named = re.search(r"(\S*pais/agent-instructions\S*\.txt)", out).group(1)
                self.assertTrue(named.endswith(f"pais/agent-instructions-{want}.txt"), named)
                self.assertTrue(os.path.isfile(os.path.join(root, named)), named)

    @_needs_ni
    def test_dry_run_calls_nothing_and_list_and_remove(self):
        lab = AppLab()
        rc, out, _ = self.run_wiz("add", "--type", "ni", "--ni-host", "ks-ni.lab", "--ni-user", "a", "--ni-password-env",
                                  "NI_PW", "--dry-run", lab=lab)
        self.assertEqual((rc, lab.calls), (0, []))
        self.assertIn("NI_HOST", out)
        self.run_wiz("add", "--type", "avi", "--avi-host", "ks-avi.lab", "--avi-user", "ro", "--avi-password-env", "AVI_PW",
                     "--yes", "--no-restart", lab=AppLab())
        _, out, _ = self.run_wiz("list")
        self.assertIn("Avi Load Balancer: ks-avi.lab", out)
        rc, out, _ = self.run_wiz("remove", "avi", "--yes", "--no-restart")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.values().get("AVI_HOST", ""), "")
        self.assertEqual(self.values().get("AVI_PASSWORD", ""), "")

    def test_a_tenant_the_account_cannot_read_is_said_and_nothing_written(self):
        # #890 review P3-1: /login ignores the tenant, so one read under X-Avi-Tenant checks it.
        before = self.raw()
        rc, _, err = self.run_wiz("add", "--type", "5", "--avi-host", "ks-avi.lab", "--avi-user", "ro", "--avi-password-env",
                                  "AVI_PW", "--avi-tenant", "nope", "--yes", "--no-restart", lab=AppLab())
        self.assertEqual(rc, 1)
        self.assertIn("테넌트 'nope'", err)
        self.assertEqual(self.raw(), before)

    @_needs_ni
    def test_old_venv_without_the_product_and_a_self_signed_certificate_are_said(self):
        # #890 review P3-3 / P3-4: an ImportError aborts with the update hint; a certificate failure says what to set.
        with mock.patch.object(wiz, "_sign_in", return_value=("", "avi_mcp 가 설치되어 있지 않음(brcm-setup update 로 최신 코드를 받으세요)")):
            rc, _, err = self.run_wiz("add", "--type", "5", "--avi-host", "a.lab", "--avi-user", "ro", "--avi-password-env",
                                      "AVI_PW", "--yes", "--no-restart", lab=AppLab())
        self.assertEqual(rc, 1)
        self.assertIn("brcm-setup update", err)

        def bad_cert(request):
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate")
        rc, _, err = self.run_wiz("add", "--type", "6", "--ni-host", "n.lab", "--ni-user", "a", "--ni-password-env", "NI_PW",
                                  "--yes", "--no-restart", lab=bad_cert)
        self.assertEqual(rc, 1)
        self.assertIn("--ni-verify-ssl false", err)

    def test_ldap_then_local_drops_the_domain_and_remove_of_nothing_aborts(self):
        args = ("--ni-host", "ks-ni.lab", "--ni-user", "a", "--ni-password-env", "NI_PW", "--yes", "--no-restart")
        self.run_wiz("add", "--type", "6", *args, "--ni-domain-type", "LDAP", "--ni-domain-value", "corp.local", lab=AppLab())
        self.run_wiz("add", "--type", "6", *args, "--ni-domain-type", "LOCAL", lab=AppLab())
        self.assertNotIn("NI_DOMAIN_VALUE", self.values())
        rc, _, err = self.run_wiz("remove", "avi", "--yes", "--no-restart")
        self.assertEqual(rc, 1)
        self.assertIn("등록되어 있지 않습니다", err)

    def test_a_password_on_the_command_line_is_refused(self):
        with self.assertRaises(SystemExit):
            wiz.main(["--env", self.env, "add", "--type", "avi", "--avi-password", "x"], io=wiz.IO())


class TestBrcmSetup(unittest.TestCase):
    def test_the_command_parses_and_is_listed(self):
        subprocess.run(["bash", "-n", SETUP], check=True)
        with open(SETUP, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("infra_setup.py", text)
        self.assertIn("infra add", text)
        # The help follows the 11-17 scope: no moving or raising flags, the swap's flag named.
        self.assertIn("--swap-primary", text)
        for gone in wiz.GONE_FLAGS:
            self.assertNotIn(gone, text)


if __name__ == "__main__":
    unittest.main()
