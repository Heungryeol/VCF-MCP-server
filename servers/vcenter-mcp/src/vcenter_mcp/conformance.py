"""Conformance sweep over every indexed operation.

You cannot call 1,367 vCenter operations to see whether they work -- most
mutate, many need preconditions, some cost money. But "cannot call them all"
is not the same as "cannot verify them all". Almost everything that breaks in
this server breaks *before* the network:

  * a path whose base prefix was never applied            -> 404 at runtime
  * an action discriminator left inside the URL string    -> malformed request
  * a schema that expands until it exhausts memory        -> hung tool call
  * a description that cannot be shrunk into the cap      -> the model guesses
  * two operations that collapse onto one identifier      -> silent wrong call

Those are properties of the spec and this code, and every one of them can be
checked for every operation offline, in seconds.

What is left -- does vCenter actually answer? -- is checked live, but only for
operations that are safe to call: GETs that need no identifier. That is a few
hundred real requests against the running appliance, and it is the part that
finds licensing, permission and version differences.

    vcenter-mcp-conformance --spec-source /opt/vcenter-mcp/specs
    vcenter-mcp-conformance --spec-source /opt/vcenter-mcp/specs --live
    vcenter-mcp-conformance --live --sample 40 --out report.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from .config import Config
from .invoker import ValidationError, build_request
from .spec_index import ApiIndex, Operation
from .tools import ToolService

log = logging.getLogger("vcenter_mcp.conformance")

UNRESOLVED = re.compile(r"[{}]")
SCHEMA_TIME_BUDGET = 2.0      # seconds for one description
SCHEMA_SIZE_BUDGET = 400_000  # characters before we call it an explosion


class Finding:
    """One problem found in one operation, ready to print or serialise."""

    def __init__(self, op: Operation, check: str, detail: str) -> None:
        """Record a problem against an operation.

        Args:
            op: The operation the problem was found in. Its id, method and
                full path are copied out, so the Operation is not retained.
            check: Which check produced it -- "url", "duplicate", "op_id" or
                "describe". `main` groups by this and treats all but
                "duplicate" as blocking.
            detail: Human-readable explanation, printed under the operation.
        """
        self.op_id = op.op_id
        self.method = op.method.upper()
        self.path = op.full_path
        self.check = check
        self.detail = detail

    def as_dict(self) -> Dict[str, str]:
        """The finding as plain strings, for the JSON report.

        Returns:
            A dict with op_id, method, path, check and detail.
        """
        return {"op_id": self.op_id, "method": self.method, "path": self.path,
                "check": self.check, "detail": self.detail}


def offline_sweep(index: ApiIndex, service: ToolService,
                  base_url: str) -> List[Finding]:
    """Every check that does not need vCenter, run over every operation.

    Args:
        index: The indexed operations; every one of them is checked, and it
            is also asked whether each op_id resolves back to its operation.
        service: Used to render `describe_api`, and for the response cap the
            rendered description is measured against.
        base_url: Origin the candidate URLs are built against. Only its
            syntax matters -- nothing here is called.

    Returns:
        Every Finding, in operation order; an empty list when the offline
        checks all pass.
    """
    findings: List[Finding] = []
    seen_targets: Dict[str, str] = {}

    for op in index.operations.values():
        # 1. the URL this operation would actually request
        try:
            dummy = {p["name"]: "PLACEHOLDER" for p in op.path_params()}
            for name in re.findall(r"\{([^}]+)\}", op.full_path):
                dummy.setdefault(name, "PLACEHOLDER")
            prepared = build_request(op, base_url, path_params=dummy,
                                     strict=False)
        except ValidationError as exc:
            findings.append(Finding(op, "url", f"cannot build a request: {exc}"))
            continue
        except Exception as exc:  # noqa: BLE001
            findings.append(Finding(op, "url", f"{type(exc).__name__}: {exc}"))
            continue

        if UNRESOLVED.search(prepared.url):
            findings.append(Finding(op, "url",
                                    f"unresolved template left in {prepared.url}"))
        if prepared.url.count("?"):
            findings.append(Finding(op, "url",
                                    "query string embedded in the path"))
        after_scheme = prepared.url.split("://", 1)[-1]
        if "//" in after_scheme:
            findings.append(Finding(op, "url", f"double slash in {prepared.url}"))

        # 2. two operations that resolve to the same call are a silent hazard
        target = f"{op.method.upper()} {op.full_path}"
        if target in seen_targets and seen_targets[target] != op.op_id:
            findings.append(Finding(op, "duplicate",
                                    f"same call as {seen_targets[target]}"))
        seen_targets.setdefault(target, op.op_id)

        # 3. the id the model will be given has to resolve back
        if index.get(op.op_id) is not op:
            findings.append(Finding(op, "op_id", "does not resolve to itself"))

        # 4. describing it must terminate, fit the cap, and stay a description
        started = time.monotonic()
        try:
            described = service.describe_api(op.op_id)
        except Exception as exc:  # noqa: BLE001
            findings.append(Finding(op, "describe",
                                    f"{type(exc).__name__}: {exc}"))
            continue
        elapsed = time.monotonic() - started
        rendered = len(json.dumps(described, ensure_ascii=False, default=str))

        if elapsed > SCHEMA_TIME_BUDGET:
            findings.append(Finding(op, "describe", f"took {elapsed:.1f}s"))
        if rendered > SCHEMA_SIZE_BUDGET:
            findings.append(Finding(op, "describe", f"expanded to {rendered} chars"))
        if rendered > service.config.max_response_chars:
            findings.append(Finding(op, "describe",
                                    f"{rendered} chars exceeds the "
                                    f"{service.config.max_response_chars} cap"))
        if "preview" in described or "error" in described:
            findings.append(Finding(op, "describe",
                                    f"not a description: keys {list(described)[:6]}"))
        for required in ("op_id", "method", "path"):
            if required not in described:
                findings.append(Finding(op, "describe", f"missing {required!r}"))

    return findings


def safe_to_call(op: Operation) -> bool:
    """A GET that needs no identifier: safe to run against a live appliance."""
    return op.method == "get" and not op.path_params() and "{" not in op.full_path


async def live_sweep(index: ApiIndex, service: ToolService,
                     sample: Optional[int], pause: float) -> Dict[str, Any]:
    """Call every safe read and record what vCenter said.

    Args:
        index: Source of candidates; only identifier-free GETs are called.
        service: Used to invoke each operation against the live appliance.
        sample: Spread roughly this many calls evenly across the sorted
            candidates; None or 0 calls all of them.
        pause: Seconds slept between calls, to keep the appliance calm.

    Returns:
        A dict with `attempted`, `by_status`, `by_category`, and `failures`
        -- op_id, path, status and a truncated detail for every response
        that was missing or 400 and above.
    """
    candidates = [op for op in index.operations.values() if safe_to_call(op)]
    candidates.sort(key=lambda o: o.full_path)
    if sample:
        step = max(1, len(candidates) // sample)
        candidates = candidates[::step][:sample]

    by_status: Counter = Counter()
    by_category: Dict[str, Counter] = defaultdict(Counter)
    failures: List[Dict[str, Any]] = []

    for number, op in enumerate(candidates, 1):
        result = await service.invoke_api(op.op_id)
        status = result.get("status")
        if status is None:
            label = result.get("error", "no_status")
        else:
            label = str(status)
        by_status[label] += 1
        by_category[op.category.split(".")[0]][label] += 1
        if status is None or status >= 400:
            failures.append({"op_id": op.op_id, "path": op.full_path,
                             "status": label,
                             "detail": str(result.get("detail")
                                           or result.get("hint") or "")[:200]})
        if number % 25 == 0:
            log.info("  %d/%d …", number, len(candidates))
        if pause:
            await asyncio.sleep(pause)

    return {"attempted": len(candidates), "by_status": dict(by_status),
            "by_category": {k: dict(v) for k, v in by_category.items()},
            "failures": failures}


def main(argv: Optional[List[str]] = None) -> int:
    """Run the sweeps, print the report, and return a shell exit code.

    Args:
        argv: Command-line arguments; None reads sys.argv. Understands
            --spec-source, --live, --sample, --pause, --out and
            --max-findings.

    Returns:
        0 when nothing blocking was found, 1 when the url, op_id or describe
        checks reported anything, and 2 when --live was asked for while the
        configuration is not usable.
    """
    parser = argparse.ArgumentParser(prog="vcenter-mcp-conformance")
    parser.add_argument("--spec-source")
    parser.add_argument("--live", action="store_true",
                        help="also call every identifier-free GET")
    parser.add_argument("--sample", type=int,
                        help="with --live, spread N calls across the surface")
    parser.add_argument("--pause", type=float, default=0.05,
                        help="seconds between live calls (default 0.05)")
    parser.add_argument("--out", help="write the full report as JSON")
    parser.add_argument("--max-findings", type=int, default=25)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    config = Config.from_env()
    if args.spec_source:
        config.spec_source = args.spec_source

    # The offline sweep only needs a syntactically valid base to build URLs
    # against, so it runs with no vCenter configured at all.
    if not config.vc_host:
        config.vc_host = "vcenter.invalid"
        log.info("VC_HOST is not set -- using a placeholder for the offline sweep")

    from .server import load_index
    index = load_index(config)

    from .vc_client import VCenterClient
    client = VCenterClient(config)
    service = ToolService(config, index, client)

    print(f"\n=== Offline sweep: {len(index.operations)} operations ===")
    started = time.monotonic()
    findings = offline_sweep(index, service, config.base_url)
    print(f"    completed in {time.monotonic() - started:.1f}s")

    grouped: Dict[str, List[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[finding.check].append(finding)

    for check in ("url", "op_id", "duplicate", "describe"):
        hits = grouped.get(check, [])
        mark = "PASS" if not hits else "FAIL"
        print(f"    [{mark}] {check:<10} {len(hits)} finding(s)")
        for finding in hits[:args.max_findings]:
            print(f"           {finding.method} {finding.path}")
            print(f"             {finding.detail}")
        if len(hits) > args.max_findings:
            print(f"           … and {len(hits) - args.max_findings} more")

    report: Dict[str, Any] = {
        "operations": len(index.operations),
        "specs": sorted(index.specs),
        "offline_findings": [f.as_dict() for f in findings],
    }

    if args.live:
        problems = config.validate()
        if problems:
            for problem in problems:
                log.error("configuration error: %s", problem)
            return 2
        safe = [op for op in index.operations.values() if safe_to_call(op)]
        print(f"\n=== Live sweep: {len(safe)} identifier-free GETs "
              f"{'(sampled to %d)' % args.sample if args.sample else ''} ===")
        print("    read-only; no operation here changes anything")
        started = time.monotonic()
        live = asyncio.run(live_sweep(index, service, args.sample, args.pause))
        print(f"    completed in {time.monotonic() - started:.1f}s")
        report["live"] = live

        total = live["attempted"]
        for status, count in sorted(live["by_status"].items(),
                                    key=lambda kv: -kv[1]):
            share = 100.0 * count / max(1, total)
            print(f"    {status:>12}  {count:5d}  {share:5.1f}%")
        if live["failures"]:
            print(f"\n    first {min(args.max_findings, len(live['failures']))} "
                  "non-2xx responses:")
            for failure in live["failures"][:args.max_findings]:
                print(f"      {failure['status']:>5}  {failure['path']}")
                if failure["detail"]:
                    print(f"             {failure['detail'][:120]}")

        asyncio.run(client.aclose())

    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        print(f"\n    full report written to {args.out}")

    blocking = [f for f in findings if f.check in ("url", "op_id", "describe")]
    print(f"\n=== {len(blocking)} blocking finding(s) ===")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
