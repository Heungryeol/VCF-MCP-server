#!/usr/bin/env python3
"""Does each product take the account the new VM is about to get? Called by deploy-ova.sh; standard library only.

Hosts, users and passwords come from the environment (VC_H/VC_U/VC_P, NSX_*, OPS_*), never from the command line.
Exit 0: accepted, or could not be told from here (said). Exit 3: a product refused an account (401/403).
"""
import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

LABELS = {"VC": "vCenter", "NSX": "NSX", "OPS": "VCF Operations"}


def request(what, host, user, password):
    base = base_of(host)
    basic = {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}
    if what == "OPS":
        return urllib.request.Request(base + "/suite-api/api/auth/token/acquire", method="POST",
                                      data=json.dumps({"username": user, "password": password}).encode(),
                                      headers={"Content-Type": "application/json", "Accept": "application/json"})
    if what == "NSX":
        return urllib.request.Request(base + "/api/v1/node/version", headers=basic)
    return urllib.request.Request(base + "/api/session", method="POST", data=b"", headers=basic)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is no answer about the account, and following one hands the password to whatever it names."""

    def redirect_request(self, *args, **kwargs):
        return None


def base_of(host):
    return f"https://[{host}]" if host.count(":") > 1 and not host.startswith("[") else f"https://{host}"


def status_of(what, host, user, password, timeout=15):
    # As the deployment itself (--noSSLVerify): these are the lab's and the customer's own appliances. No proxy either.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context),
                                         NoRedirect())
    try:
        with opener.open(request(what, host, user, password), timeout=timeout) as answer:
            body = answer.read()
            if what != "NSX":
                close(opener, what, host, body)
            return answer.status
    except urllib.error.HTTPError as exc:
        return exc.code


def close(opener, what, host, body):
    try:
        got = json.loads(body)
        if what == "VC":
            req = urllib.request.Request(base_of(host) + "/api/session", method="DELETE", headers={"vmware-api-session-id": str(got)})
        else:
            req = urllib.request.Request(base_of(host) + "/suite-api/api/auth/token/release", method="POST", data=b"",
                                         headers={"Authorization": f"vRealizeOpsToken {got['token']}"})
        opener.open(req, timeout=5).close()
    except Exception:  # a courtesy: the session times out by itself
        pass


def main(env=os.environ):
    bad = False
    for what, label in LABELS.items():
        host = env.get(what + "_H", "").strip()
        if not host:
            continue
        user = env.get(what + "_U", "")
        if "/" in host:
            print(f"  [WARN] {label} {host}: write the name or address only, without https:// or a path -- not checked")
            continue
        try:
            status = status_of(what, host, user, env.get(what + "_P", ""))
        except Exception as exc:  # the reason's own text only: no request, so no password
            print(f"  [WARN] {label} {host}: could not be reached from here ({getattr(exc, 'reason', exc)}) -- run brcm-setup check on the VM")
            continue
        if status in (200, 201):
            print(f"  [ OK ] {label} {host}: {user} logged in")
        elif status in (401, 403):
            bad = True
            print(f"  [FAIL] {label} {host}: refused {user} (HTTP {status}) -- wrong password, a locked account, or no role")
        else:
            print(f"  [WARN] {label} {host}: HTTP {status}, could not tell -- run brcm-setup check on the VM")
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
