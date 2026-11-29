"""The versions of an environment: its vCenters' and its ESXi hosts' (the admin, 11-18).

"vCenter 8 환경 버전 알려줘" was the mounted vCenter's own version (9.1.1 on 159) -- not the vSphere 8 environment's,
and no word of which infrastructure it was. infra.py chooses the infrastructures as its kind sentences do ("vSphere 8
환경", "8버전 환경", "VCF 9 환경", "ks-vcs8 환경"); this module asks each of their vCenters two things at once and lays
the answers in one table: the vCenter's row and every ESXi host's, version and build.

- vcenter_server_info: the vCenter's own version and build. Not the builds table's vCenter row: the product puts that
  row last, and its list stops at 15 rows -- with more than 14 hosts the row was cut off (review R725b-1).
- The product's builds table (vcenter_mcp FLEET_QUERIES "host_builds"), asked with "vCenter" and "빌드" in it: its
  headline counts every host by version and build ("ESXi 버전 2종 — 8.0.3 build 1 ×25, …"), whatever part of the
  table came back. The count and the mix are that headline's; the rows are what came back, and the answer says so
  when that is not all of them (R725b-1·2).

Each call is held to the overview's timeout and budget; a vCenter that does not answer is a row that says so and its
hosts are "확인 못 함", never "0대" (CLAUDE.md rule 1, R725b-3). Infrastructures past MAX_INFRAS are named as not
read (R725b-4).

Known limit (as infra.run): asking the mounted vCenter its builds table replaces what its "나머지 보여줘" continues
(R725b-6); a legacy copy's question is told to the fleet router (fleet.note_side_call), which replays the user's list.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

from .incident import Asker, _rows
from .vmtopo import fitting_or_last

# The builds table with its headline: "esxi"/"호스트" and "버전" take the product's host_builds sweep, and "vCenter"
# / "빌드" ask for the whole stack -- the headline that counts every host by build (tools.host_build_headline).
REQUEST = "vCenter 와 ESXi 호스트 버전 빌드 보여줘"
INFO_TOOL = "vcenter_server_info"
VIEW = "versions"
# The product's Korean column labels (VC_TABLE_LABELS=ko, as on 159) back to its own names.
_EN = {"이름": "name", "제품": "product", "버전": "version", "빌드": "build", "연결 상태": "connection_state",
       "클러스터": "cluster"}
_PARTIAL = re.compile(r"(\d+)\s*of\s*(\d+)\s*rows", re.I)
# "❗ ESXi 버전 2종 — 9.1.0 build 24500000 ×3, 9.1.0 build 24400000 ×1 · vCenter: …"
_MIX = re.compile(r"ESXi\s*버전\s*\d+종\s*—\s*(.+?)(?:\s*·\s*vCenter:|\.\s|\.$|$)")
_MIX_ITEM = re.compile(r"([^,]+?)\s*×\s*(\d+)")
# Infrastructures read at most: an estate's every vCenter in one table would never fit the cap anyway.
MAX_INFRAS = 6
NOT_READ = "확인 못 함"


def _table(payload: Dict[str, Any]) -> Tuple[str, str]:
    data = payload.get("data")
    if isinstance(data, dict):
        return str(data.get("table") or ""), str(data.get("_note") or "")
    return str(payload.get("table") or payload.get("reply") or ""), ""


def _is_vc(row: Dict[str, str]) -> bool:
    return "vcenter" in str(row.get("product") or "").lower() or row.get("cluster") == "(vCenter)"


def read_mix(headline: str) -> Optional[List[Tuple[str, int]]]:
    """[(label, hosts)] of every host, from the builds table's headline; None when the headline has no count."""
    m = _MIX.search(headline or "")
    if not m:
        return None
    items = [(label.strip(), int(n)) for label, n in _MIX_ITEM.findall(m.group(1))]
    return items or None


def read_builds(payload: Any) -> Dict[str, Any]:
    """{"hosts": [rows that came back], "mix": [(label, n)] of every host or None, "total": every host or None} from
    the builds table, or {"error"} when the answer is not that table."""
    if not isinstance(payload, dict):
        return {"error": "JSON 답 없음(도구 오류)"}
    if payload.get("error"):
        return {"error": f"error={str(payload['error'])[:40]}"}
    table, note = _table(payload)
    rows = [{_EN.get(k, k): v for k, v in r.items()} for r in _rows(table)]
    if not rows or "name" not in rows[0] or "version" not in rows[0]:
        header = list((_rows(table) or [{}])[0])
        return {"error": f"버전 표가 아님(받은 열: {'·'.join(header[:5]) or '없음'})"}
    hosts = [r for r in rows if not _is_vc(r)]
    mix = read_mix(str(payload.get("headline") or ""))
    partial = _PARTIAL.search(note)
    if mix:
        total = sum(n for _, n in mix)
    elif not partial:
        total = len(hosts)
    else:
        # Cut short and no headline count: how many of its rows are hosts is not known (the vCenter's may be one).
        total = None
    return {"hosts": hosts, "mix": mix, "total": total, "partial": bool(partial) or (total is not None and total > len(hosts))}


def read_vcenter(payload: Any) -> Dict[str, str]:
    """{"version", "build"} from vcenter_server_info, {} when it did not say."""
    vc = payload.get("vcenter") if isinstance(payload, dict) else None
    appliance = vc.get("appliance") if isinstance(vc, dict) and isinstance(vc.get("appliance"), dict) else {}
    return {k: str(appliance.get(k) or "") for k in ("version", "build") if appliance.get(k)}


def _cell(text: Any) -> str:
    text = str(text if text is not None else "").replace("|", "/").replace("\n", " ").strip()
    return text or "-"


def _mix_of(hosts: List[Dict[str, str]]) -> List[Tuple[str, int]]:
    counts: Dict[str, int] = {}
    for h in hosts:
        label = f"{h.get('version') or '?'} build {h.get('build') or '?'}"
        counts[label] = counts.get(label, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


class Read:
    """One vCenter's answers: `parts` is read_builds' result ({"error"} when not asked or not answered), `vc` the
    vCenter's own version and build ({} when not read)."""

    def __init__(self, infra, site, parts: Dict[str, Any], vc: Optional[Dict[str, str]] = None, why_vc: str = ""):
        self.infra, self.site, self.parts, self.vc, self.why_vc = infra, site, parts, vc or {}, why_vc

    @property
    def ok(self) -> bool:
        return "error" not in self.parts


async def read(pool, timeout: float, budget: float, max_sites: int) -> Tuple[List[Read], Dict[str, str]]:
    """Ask every vCenter of the infrastructures in `pool` its version and its builds table, in parallel."""
    from .infra import NO_ACCOUNT, note_release, read_info
    asked: Dict[str, str] = {}
    left = max_sites

    async def one(infra, site, ask_it: bool) -> Read:
        if site.call is None:
            return Read(infra, site, {"error": NO_ACCOUNT}, why_vc=NO_ACCOUNT)
        if not ask_it:
            asked[f"{site.host}:versions"] = "skipped"
            return Read(infra, site, {"error": "읽지 않음(vCenter 상한)"}, why_vc="읽지 않음(vCenter 상한)")
        ask = Asker(site.call, timeout, budget)
        (got, why), (info, why_info) = await asyncio.gather(
            ask("versions", "vcenter_query", {"request": REQUEST}), ask("info", INFO_TOOL, {}))
        parts = read_builds(got) if not why else {"error": why}
        vc = read_vcenter(info) if not why_info else {}
        if not why_info:
            note_release(site.host, read_info(info))
        for key, state in ask.read.items():
            bad = (key == "versions" and "error" in parts) or (key == "info" and not vc)
            asked[f"{site.host}:{key}"] = "unread" if state == "ok" and bad else state
        return Read(infra, site, parts, vc, why_info or ("" if vc else "서버 정보에 버전 없음"))

    jobs = []
    for infra in pool:
        for site in infra.sites:
            jobs.append(one(infra, site, left > 0))
            left -= site.call is not None
    return list(await asyncio.gather(*jobs)), asked


def _short(name: str) -> str:
    return name.split(".")[0]


def _row(cells: List[str]) -> str:
    """One line of the table: the header and every kind of row are put together the same way, in one place."""
    return "| " + " | ".join(cells) + " |"


def _rows_of(r: Read, by_infra: bool, hosts_shown: Optional[int]) -> List[str]:
    """The table rows of one vCenter: its own, then its hosts -- `hosts_shown` of them (None all; 0 the versions
    counted on one line; -1 none, the first line carries them)."""
    lead = [_cell(_short(r.infra.name))] if by_infra else []
    vc = ["vCenter", _cell(r.site.host)]
    if r.vc:
        vc += [_cell(r.vc.get("version")), _cell(r.vc.get("build")), "-"]
    else:
        vc += [f"{NOT_READ}: {_cell(r.why_vc)}", "-", "-"]
    out = [_row(lead + vc)]
    if not r.ok:
        out.append(_row(lead + ["ESXi", NOT_READ, _cell(r.parts["error"]), "-", "-"]))
        return out
    hosts = r.parts["hosts"]
    if hosts_shown is not None and hosts_shown < 0:
        return out
    if hosts_shown == 0 and hosts:
        mix = r.parts.get("mix") or _mix_of(hosts)
        whole = r.parts.get("mix") is not None or not r.parts.get("partial")
        count = f"{sum(n for _, n in mix)}대" if whole else f"받은 {len(hosts)}대"
        out.append(_row(lead + ["ESXi", count, _cell(", ".join(f"{l} ×{n}" for l, n in mix)), "-", "-"]))
        return out
    for h in hosts[:hosts_shown] if hosts_shown is not None else hosts:
        out.append(_row(lead + ["ESXi", _cell(h.get("name")), _cell(h.get("version")),
                               _cell(h.get("build")), _cell(h.get("cluster"))]))
    return out


def _infra_line(infra, mine: List[Read], kind: str, brief: bool) -> str:
    """"ks-vcs8.rainbow.lab(vSphere 8.0): vCenter 1대, ESXi 40대(버전 3종)" -- what was not read said as such."""
    good = [r for r in mine if r.ok]
    vcs = f"vCenter {len(mine)}대"
    if any(not r.vc for r in mine):
        vcs += f"(그중 {sum(1 for r in mine if not r.vc)}대 버전 {NOT_READ})"
    if not good:
        esx = f"ESXi {NOT_READ}"
    else:
        known = [r for r in good if r.parts.get("total") is not None]
        total = sum(r.parts["total"] for r in known)
        mixes = [r.parts.get("mix") or (_mix_of(r.parts["hosts"]) if not r.parts.get("partial") else None) for r in good]
        kinds = len({label for m in mixes if m for label, _ in m})
        esx = f"ESXi {total}대" + (f"(버전 {kinds}종)" if kinds and all(mixes) else "")
        if len(known) < len(good):
            esx += " + 대수 모름 vCenter " + str(len(good) - len(known)) + "대"
        if len(good) < len(mine):
            esx += f", vCenter {len(mine) - len(good)}대의 ESXi 는 {NOT_READ}"
    name = _short(infra.name) if brief else infra.name
    return f"{name}{f'({kind})' if kind and not brief else ''}: {vcs}, {esx}"


def compose(title: str, reads: List[Read], notes: List[str], kind_of, hosts_shown: Optional[int] = None,
            infras_shown: Optional[int] = None, brief: bool = False, left_out: Optional[List[str]] = None) -> str:
    seen: List[Any] = []
    for r in reads:
        if r.infra not in seen:
            seen.append(r.infra)
    by_infra = len(seen) > 1
    shown = seen[:infras_shown] if infras_shown is not None else seen
    folded = [i.name for i in seen[len(shown):]] + list(left_out or [])
    lines = []
    parts = []
    for infra in shown:
        mine = [r for r in reads if r.infra is infra]
        kind = kind_of(infra, [r.vc.get("version", "") for r in mine])
        parts.append(_infra_line(infra, mine, kind, brief))
    lines.append(f"**{title}** — " + "; ".join(parts) + ".")
    lines += [n for n in notes if n]
    if folded:
        lines.append(f"표에 없는 인프라 {len(folded)}개(읽지 않음 또는 상한): {', '.join(_short(n) for n in folded)}")
    head = (["인프라"] if by_infra else []) + ["구분", "이름", "버전", "빌드", "클러스터"]
    lines += ["", _row(head), "|" + "---|" * len(head)]
    for r in reads:
        if r.infra in shown:
            lines += _rows_of(r, by_infra, hosts_shown)
    if hosts_shown is None or hosts_shown > 0:
        for r in reads:
            if r.infra in shown and r.ok and r.parts.get("partial"):
                total = r.parts.get("total")
                lines.append(f"{r.site.host}: ESXi {f'{total}대 중 ' if total is not None else ''}"
                             f"{min(len(r.parts['hosts']), hosts_shown if hosts_shown is not None else 10**6)}대만 표에 적음"
                             + (" — 대수·버전 분포는 첫 줄이 전체" if r.parts.get("mix") else " — 전체 대수는 받지 못함"))
    if hosts_shown is not None:
        lines.append("※ 상한 때문에 ESXi 호스트는 " + ({0: "버전별 대수로 줄였습니다.", -1: "첫 줄의 대수로만 적었습니다."}
                                                 .get(hosts_shown, f"vCenter 마다 {hosts_shown}대까지만 적었습니다.")))
    return "\n".join(lines)


def build(title: str, reads: List[Read], asked: Dict[str, str], notes: List[str], chips: List[str], kind_of,
          limit: int, left_out: Optional[List[str]] = None) -> Dict[str, Any]:
    """The fullest answer that fits: every host, then fewer per vCenter, then each vCenter's versions counted, then
    no host rows; then without chips, then the first line shortened, then infrastructures folded from the end (named).
    Every vCenter row of an infrastructure shown stays."""
    failed = sorted(k for k, v in asked.items() if v != "ok")
    base = {"status": "ok", "ok": True,
            "note": "Print `reply` as is -- every row. A cell that says 확인 못 함 was not read: do not fill it in.",
            "used": {"source": "gateway-infra", "view": VIEW, "infra": list(dict.fromkeys(r.infra.name for r in reads)),
                     "calls": f"{sum(1 for v in asked.values() if v == 'ok')} read, {len(failed)} not",
                     "read": {k: asked[k] for k in failed}}}
    slim = dict(base, used=dict(base["used"], read={"…": f"{len(failed)}건"} if failed else {}))
    infras = len(dict.fromkeys(id(r.infra) for r in reads))
    most = max([len(r.parts.get("hosts") or []) for r in reads] + [0])
    hosts = [None] + [n for n in (8, 4, 2) if n < most] + [0, -1]

    def shapes():
        for with_next in ((True, False) if chips else (False,)):
            for shown in hosts:
                yield base, with_next, shown, None, False
        for shell in (base, slim):
            for keep in range(infras, 0, -1):
                yield shell, False, -1, keep, True

    # A generator: a shape past the first that fits is never composed.
    return fitting_or_last((dict(shell, reply=compose(title, reads, notes, kind_of, shown, keep, brief, left_out),
                                 **({"next": chips} if with_next else {}))
                            for shell, with_next, shown, keep, brief in shapes()), limit, base)
