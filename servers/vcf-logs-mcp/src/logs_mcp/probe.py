"""Find how this lab's log service accepts a search (read-only).

    python -m logs_mcp.probe --env-file /etc/brcm-mcp/brcm-mcp.env     (= brcm-setup logs-probe)

Signs in exactly as the server does (Operations token -> exchange for
"ops-li"), then sends one tiny search (match_all, size 1) to each
combination of path, port and auth header, and prints the HTTP status of
each. The first lab answered 403 to the spec's own combination; this
shows which one the appliance takes, so it can be set in the env file
(LOGS_PORT, LOGS_AUTH_HEADER, LOGS_AUTH_SCHEME) instead of guessed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any, Dict, Tuple

import httpx

from .api_client import LogsClient, LogsError, hit_parts
from . import envfile
from .config import Config
from .patterns import AUDIT_LINE


def _env_file(path: str) -> None:
    envfile.load(path)


def _last_hour(cfg: Config) -> Dict[str, Any]:
    """A time filter for the hour up to now, on the field the tools use."""
    now = int(time.time() * 1000)
    return {"range": {cfg.time_field: {"gte": str(now - 3600_000), "lte": str(now)}}}


def _host_check(cfg: Config, hour: Dict[str, Any], key: str, host: str) -> Tuple[str, Dict[str, Any]]:
    """(label, query) counting a host's lines under its full or short name."""
    short = host.split(".")[0]
    return (f"{key:<10} {host} (or {short})",
            {"bool": {"filter": [hour, {"bool": {"should": [
                {"match_phrase": {cfg.host_field: host}},
                {"prefix": {cfg.host_field: short}}]}}]}})


async def run(cfg: Config) -> int:
    client = LogsClient(cfg)
    try:
        await client._ops_login()
        await client._exchange()
    except LogsError as exc:
        print(f"sign-in failed: {exc}")
        return 1
    svc = client._service
    shown = {k: v for k, v in (svc or {}).items() if k != "certificates"}
    print(f"exchange: {shown or 'no service details'}")
    base = client.logs_base
    host = base.split("://", 1)[1].split("/")[0].split(":")[0]
    bases = [base] + [f"https://{host}:{p}" for p in (9543, 443, 8000) if f":{p}" not in base]
    jwt = client._jwt or ""
    headers = {"X-JWT-Token": {"X-JWT-Token": jwt},
               "Authorization: Bearer": {"Authorization": f"Bearer {jwt}"},
               "Authorization: OpsToken": {"Authorization": f"OpsToken {jwt}"}}
    body = {"query": {"match_all": {}}, "size": 1}
    ok = []
    async with httpx.AsyncClient(verify=cfg.tls_verify(), timeout=20) as http:
        for b in bases:
            for path in ("/api/v2/logs/search", "/api/v2/search"):
                for label, h in headers.items():
                    try:
                        r = await http.post(b + path, json=body, headers={"Accept": "application/json", **h})
                        note = r.text[:90].replace("\n", " ")
                        status = r.status_code
                    except httpx.HTTPError as exc:
                        status, note = "-", f"{type(exc).__name__}"
                    print(f"  {status!s:>4}  {b}{path}  [{label}]  {note}")
                    if status == 200:
                        ok.append((b, path, label))
    if ok:
        await _fields(client, cfg)
        await _audit(client, cfg)
        await _lab_checks(client, cfg)
        await _aggregations(client, cfg)
    await client.aclose()
    if ok:
        b, path, label = ok[0]
        port = b.rsplit(":", 1)[-1] if b.count(":") > 1 else ""
        print("\nworks: " + f"{b}{path} [{label}]")
        print("set in /etc/brcm-mcp/brcm-mcp.env (brcm-setup config):")
        if port and port.isdigit():
            print(f"  LOGS_PORT={port}")
        if label != "X-JWT-Token":
            name, _, scheme = label.partition(": ")
            print(f"  LOGS_AUTH_HEADER={name}\n  LOGS_AUTH_SCHEME={scheme}")
        if not (port and port.isdigit()) and label == "X-JWT-Token":
            print("  nothing -- the defaults already reach it (the server falls back to this path itself)")
        return 0
    print("\nno combination answered 200 -- if all are 403, the Operations account has no log access "
          "(VCF Operations > Administration > Access: give the service account a role with log search).")
    return 1


async def _fields(client: LogsClient, cfg: Config) -> None:
    """Check that the field names the tools filter on exist in this store.

    `check` lists the fields of one line, but text and timestamp are
    built-in and never show there; a wrong name only shows as "0 lines".
    """
    hour = _last_hour(cfg)
    print("\nfield names the tools use (LOGS_*_FIELD):")
    try:
        first = await client.search({"query": {"match_all": {}}, "size": 1})
        hits = (first.get("events") or {}).get("hits") or []
        host = hit_parts(hits[0], (cfg.host_field,))[1] if hits else ""
    except LogsError as exc:
        print(f"  could not read a line: {exc}")
        return
    checks = [(f"time  '{cfg.time_field}' last 1h", {"bool": {"filter": [hour]}}),
              (f"text  '{cfg.text_field}' prefix 'err'", {"bool": {"filter": [hour, {"prefix": {cfg.text_field: "err"}}]}})]
    if host:
        checks.append((f"host  '{cfg.host_field}' = {host}",
                       {"bool": {"filter": [hour, {"match_phrase": {cfg.host_field: host}}]}}))
    else:
        print(f"  host  '{cfg.host_field}': not in the newest line (LOGS_HOST_FIELD?)")
    # Which senders this store holds, under which names: Operations calls a
    # host esx08.rainbow.lab, syslog may send esx08 or an IP. Hosts that are
    # quiet in the newest lines still show in the per-name checks below.
    try:
        recent = await client.search({"query": {"bool": {"filter": [hour]}}, "size": 2000,
                                      "sort": [{cfg.time_field: {"order": "desc"}}]})
        counts: dict = {}
        for h in (recent.get("events") or {}).get("hits") or []:
            name = _stored_host(h, cfg) or f"{hit_parts(h, ())[1] or '?'}[no {cfg.host_field}]"
            counts[name] = counts.get(name, 0) + 1
        print(f"  senders in the newest {sum(counts.values())} lines: "
              + ", ".join(f"{n} {c}" for n, c in sorted(counts.items(), key=lambda kv: -kv[1])[:15]))
        # The lab's Logs appliance (ks-logs) wrote its own lines without the
        # host field: only the sender address named it, and a host search for
        # it counted 0 of ~300 lines (logs-probe 2026-10-16).
        if any(n.endswith(f"[no {cfg.host_field}]") for n in counts):
            print(f"    [no {cfg.host_field}]: those lines have no '{cfg.host_field}' field, so a host search "
                  "cannot find them; the name shown is the sending address")
    except LogsError as exc:
        print(f"  senders: {exc}")
    for key, host in sorted(cfg.product_hosts.items()):
        checks.append(_host_check(cfg, hour, key, host))
    for extra in os.environ.get("LOGS_PROBE_HOSTS", "").split(","):
        if extra.strip():
            checks.append(_host_check(cfg, hour, "host", extra.strip()))
    for label, q in checks:
        try:
            out = await client.search({"query": q, "size": 1, "trackTotalHits": True})
            total = (out.get("events") or {}).get("total")
            # time/text at 0 points at a field name; a named host at 0 (with the
            # host field working) means it does not send its syslog here.
            why = "   <- 0: wrong field name?" if label.startswith(("time", "text", "host  '")) \
                else "   <- 0: this host sends no syslog to this log service"
            print(f"  {label}: {total} lines" + (why if not total else ""))
        except LogsError as exc:
            print(f"  {label}: refused -- {exc}")


async def _audit(client: LogsClient, cfg: Config) -> None:
    """Find a must_not that keeps Kubernetes audit records out of the search.

    On the first lab the phrase "audit.k8s.io" excluded nothing: ks-vsp's
    error search came back as 2000 audit lines. This shows one audit line's
    fields and how many lines each candidate clause matches, so the one that
    matches the audit records can be set as LOGS_AUDIT_EXCLUDE.
    """
    hour = _last_hour(cfg)
    print("\nKubernetes audit records (LOGS_AUDIT_EXCLUDE):")
    try:
        recent = await client.search({"query": {"bool": {"filter": [hour]}}, "size": 2000,
                                      "sort": [{cfg.time_field: {"order": "desc"}}]})
    except LogsError as exc:
        print(f"  could not read: {exc}")
        return
    sample = next((h for h in (recent.get("events") or {}).get("hits") or []
                   if AUDIT_LINE.search(hit_parts(h, (cfg.host_field,))[2])), None)
    if not sample:
        print("  none in the newest 2000 lines -- nothing to exclude")
        return
    fields = [f for f in (sample.get("msgContent") or {}).get("fields") or [] if isinstance(f, dict)]
    shown = [f"{f.get('internalName') or f.get('displayName')}={str(f.get('value'))[:40]}" for f in fields]
    print("  fields of one audit line: " + (", ".join(shown) or "(none)"))
    text = hit_parts(sample, (cfg.host_field,))[2]
    print(f"  its text starts: {text[:90]}")
    candidates = [{"match_phrase": {cfg.text_field: "audit.k8s.io"}},
                  {"match_phrase": {cfg.text_field: "audit k8s io"}}]
    # A field the audit records carry (log_type, app ...) is the most exact
    # exclusion; a bare prefix "audit" would also drop real lines that say
    # "audit", so it is tried last.
    for f in fields:
        name, val = str(f.get("internalName") or ""), str(f.get("value") or "")
        if name and val and len(val) <= 40 and name not in (cfg.host_field, "hostname"):
            candidates.append({"match_phrase": {name: val}})
    candidates += [{"match_phrase": {cfg.text_field: "apiVersion"}}, {"prefix": {cfg.text_field: "audit"}}]
    best = None
    for c in candidates[:12]:
        try:
            out = await client.search({"query": {"bool": {"filter": [hour, c]}}, "size": 50,
                                       "sort": [{cfg.time_field: {"order": "desc"}}], "trackTotalHits": True})
        except LogsError as exc:
            print(f"  {json.dumps(c, ensure_ascii=False)}: refused -- {exc.detail[:60]}")
            continue
        hits = (out.get("events") or {}).get("hits") or []
        audit = sum(1 for h in hits if AUDIT_LINE.search(hit_parts(h, (cfg.host_field,))[2]))
        total = (out.get("events") or {}).get("total")
        share = f"{audit}/{len(hits)} audit" if hits else "-"
        print(f"  {json.dumps(c, ensure_ascii=False)}: {total} lines, newest 50: {share}")
        if hits and audit == len(hits) and best is None:
            best = c
    if best:
        print(f"  -> set LOGS_AUDIT_EXCLUDE='[{json.dumps(best, ensure_ascii=False)}]' (brcm-setup config)")
    else:
        print("  -> no clause matched only audit lines; send this output")


async def _aggregations(client: LogsClient, cfg: Config) -> None:
    """Does this store answer `aggregations` (QueryRequest.aggregations of the 9.1 spec)?

    The tools count by reading lines (first and last 1,000 of a window). A count of lines by hour, by host, or by the
    value of an extracted field (ServerTime, TotalTime of a load balancer's access log) would be an aggregation inside
    the store -- whether it works here, and whether a named field can be aggregated, is not known offline (159 lab
    check of a customer's LB latency inquiry, 2026-11-19). Read-only, size 0, one aggregation a request so the answer
    has one shape. Fields to try: `brcm-setup logs-probe --field ServerTime --field TotalTime`.
    """
    day = {"range": {cfg.time_field: {"gte": str(int(time.time() * 1000) - 86400_000)}}}
    print("\naggregations (what a field-level count would need):")
    tries = [("date_histogram 1h, last 24h", {"per_hour": {"date_histogram": {"field": cfg.time_field, "fixed_interval": "1h"}}}),
             (f"multi_terms by '{cfg.host_field}'", {"by_host": {"multi_terms": {"terms": [{"field": cfg.host_field}], "size": 5}}})]
    for f in [x.strip() for x in os.environ.get("LOGS_PROBE_FIELDS", "").split(",") if x.strip()]:
        tries.append((f"field '{f}': value_count", {"n": {"value_count": {"field": f}}}))
        tries.append((f"field '{f}': max", {"top": {"max": {"field": f}}}))
        tries.append((f"field '{f}': multi_terms (distinct values, 5)", {"v": {"multi_terms": {"terms": [{"field": f}], "size": 5}}}))
    for label, aggs in tries:
        try:
            out = await client.search({"query": {"bool": {"filter": [day]}}, "size": 0, "aggregations": aggs})
        except LogsError as exc:
            print(f"  {label}: refused -- {exc.kind} {str(exc.detail)[:100]}")
            continue
        got = out.get("aggregations")
        if got is None:
            print(f"  {label}: answered without 'aggregations' (response keys: {', '.join(sorted(out))})")
            continue
        text = json.dumps(got, ensure_ascii=False)
        print(f"  {label}: {text[:220]}{' ...' if len(text) > 220 else ''}")
    if not os.environ.get("LOGS_PROBE_FIELDS", "").strip():
        print("    (to try a field of a load balancer's access log: brcm-setup logs-probe --field ServerTime --field TotalTime;"
              " a field that is not extracted in this store is refused or counts 0)")


def _stored_host(hit: Dict[str, Any], cfg: Config) -> str:
    """The host as the store keeps it in the host field, or "" when the line
    has none (hit_parts would fall back to the sender address)."""
    for f in (hit.get("msgContent") or hit).get("fields") or []:
        if isinstance(f, dict) and str(f.get("internalName") or f.get("displayName") or "").lower() == cfg.host_field:
            return str(f.get("value") or "")
    return ""


async def _lab_checks(client: LogsClient, cfg: Config) -> None:
    """What 2026-10-16's fixes assumed about this store, unverified offline.

    - How the host field holds a name: the exact count (_host_total) uses
      match_phrase on the full and short names; on a keyword field only the
      stored form matches, on a text field the short name also matches the FQDN.
    - Event IDs (esx.problem.*, vob.*) are searched as text phrases, which
      only works if vobd prints them in the line.
    - A named-host question now fetches up to fetch_limit lines with its
      total; this shows what that costs next to a count-only search.
    """
    hour = _last_hour(cfg)
    day = {"range": {cfg.time_field: {"gte": str(int(time.time() * 1000) - 86400_000)}}}
    print("\nassumptions of the 2026-10-16 fixes:")
    try:
        recent = await client.search({"query": {"bool": {"filter": [hour]}}, "size": 500,
                                      "sort": [{cfg.time_field: {"order": "desc"}}]})
        counts: dict = {}
        for h in (recent.get("events") or {}).get("hits") or []:
            # The host field only: a name taken from the sender address is not
            # searchable, and the first lab run measured the cost on such a
            # name (ks-logs, 0 lines of 0) -- a number that said nothing.
            name = _stored_host(h, cfg)
            if name:
                counts[name] = counts.get(name, 0) + 1
    except LogsError as exc:
        print(f"  could not read: {exc}")
        return
    hosts = [h for h in os.environ.get("LOGS_PROBE_HOSTS", "").split(",") if h.strip()]
    hosts += [n for n, _ in sorted(counts.items(), key=lambda kv: -kv[1]) if "." in n][:1]
    for host in dict.fromkeys(h.strip() for h in hosts):
        short = host.split(".")[0]
        forms = [("match_phrase full", {"match_phrase": {cfg.host_field: host}}),
                 ("match_phrase short", {"match_phrase": {cfg.host_field: short}}),
                 ("prefix short", {"prefix": {cfg.host_field: short}}),
                 ("term full", {"term": {cfg.host_field: host}})]
        got = []
        for label, clause in forms:
            try:
                out = await client.search({"query": {"bool": {"filter": [hour, clause]}}, "size": 0,
                                           "trackTotalHits": True})
                got.append(f"{label} {(out.get('events') or {}).get('total')}")
            except LogsError as exc:
                got.append(f"{label} refused({exc.kind})")
        print(f"  host field '{cfg.host_field}' for {host}, last 1h: " + ", ".join(got))
    print("    (match_phrase short = full: names are tokens; short 0 and full > 0: whole names (keyword);"
          " prefix short > full: a longer name such as esx10 shares the prefix)")
    for phrase in ("esx.problem", "esx.audit", "vob."):
        try:
            out = await client.search({"query": {"bool": {"filter": [day, {"match_phrase": {cfg.text_field: phrase}}]}},
                                       "size": 1, "trackTotalHits": True})
            hits = (out.get("events") or {}).get("hits") or []
            sample = hit_parts(hits[0], (cfg.host_field,)) if hits else None
            print(f"  text has '{phrase}', last 24h: {(out.get('events') or {}).get('total')} lines"
                  + (f" -- e.g. {sample[1]}: {sample[2][:90]}" if sample else ""))
        except LogsError as exc:
            print(f"  text has '{phrase}': refused -- {exc}")
    # Topic words are one token each: does "vmnic" match "vmnic2"? The tool asks both forms
    # since 2026-10-19; these counts say whether the prefix is what finds them.
    # vsan/lsom/edac are NOT prefixed by the tool: their prefixes took program names and UUIDs
    # (QA H2); the counts show how much a prefix would add before anyone turns it on.
    for word in ("vmnic", "resync", "certificate", "vmotion", "vsan", "lsom", "edac"):
        got = []
        for label, clause in (("match_phrase", {"match_phrase": {cfg.text_field: word}}),
                              ("prefix", {"prefix": {cfg.text_field: word}})):
            try:
                out = await client.search({"query": {"bool": {"filter": [day, clause]}}, "size": 0,
                                           "trackTotalHits": True})
                got.append(f"{label} {(out.get('events') or {}).get('total')}")
            except LogsError as exc:
                got.append(f"{label} refused({exc.kind})")
        print(f"  text word '{word}', last 24h: " + ", ".join(got))
    print("    (prefix > match_phrase: glued forms like vmnic2 exist and only a prefix finds them; the tool prefixes "
          "vmnic/certificate/vmotion only and names resync's forms as words)")
    # The Logs appliance's own lines have no host field; the tool reads them with must_not exists
    # (BACKLOG #74). Whether this store takes "exists" and how many lines that is.
    try:
        out = await client.search({"query": {"bool": {"filter": [hour],
                                                      "must_not": [{"exists": {"field": cfg.host_field}}]}},
                                   "size": 20, "trackTotalHits": True,
                                   "sort": [{cfg.time_field: {"order": "desc"}}]})
        hits = (out.get("events") or {}).get("hits") or []
        senders = sorted({hit_parts(h, ())[1] or "?" for h in hits if isinstance(h, dict)})
        print(f"  lines without '{cfg.host_field}', last 1h: {(out.get('events') or {}).get('total')}"
              f" -- senders of the newest {len(hits)}: {', '.join(senders) or '-'}")
    except LogsError as exc:
        print(f"  lines without '{cfg.host_field}': exists refused ({exc.kind}) -- the Logs appliance's own lines stay unreadable")
    busiest = next(iter(sorted(counts.items(), key=lambda kv: -kv[1])), None)
    if busiest:
        name = busiest[0]
        clause = {"match_phrase": {cfg.host_field: name}}
        for size in (0, cfg.fetch_limit):
            started = time.monotonic()
            try:
                out = await client.search({"query": {"bool": {"filter": [hour, clause]}}, "size": size,
                                           "trackTotalHits": True})
                n = len((out.get("events") or {}).get("hits") or [])
                print(f"  cost for {name}, last 1h, size {size}: {int((time.monotonic() - started) * 1000)} ms,"
                      f" {n} lines back of {(out.get('events') or {}).get('total')}")
            except LogsError as exc:
                print(f"  cost size {size}: refused -- {exc}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="logs-probe")
    ap.add_argument("--env-file", default="/etc/brcm-mcp/brcm-mcp.env")
    ap.add_argument("hosts", nargs="*", help="host names to count lines for, e.g. esx08.rainbow.lab")
    ap.add_argument("--field", action="append", default=[],
                    help="a log field to try in an aggregation, e.g. ServerTime (repeat for more)")
    args = ap.parse_args(argv)
    if args.field:
        os.environ["LOGS_PROBE_FIELDS"] = ",".join(args.field)
    if args.hosts:
        os.environ["LOGS_PROBE_HOSTS"] = ",".join(args.hosts)
    _env_file(args.env_file)
    return asyncio.run(run(Config.from_env()))


if __name__ == "__main__":
    sys.exit(main())
