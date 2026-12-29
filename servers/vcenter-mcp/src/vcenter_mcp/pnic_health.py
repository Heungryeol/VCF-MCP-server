"""Physical NIC health: link state, which virtual switch a vmnic serves, and its error and drop counts.

On 2026-11-21 "vmnic 다운된 것 있어?", "물리 NIC 오류 카운터" and "esx08 vmnic2 rx errors" were all answered with
the uplink neighbour table (which ToR switch each vmnic is cabled to), "NIC 에러 카운터 보여줘" with the network
list, and "호스트 NIC 패킷 드롭 있어?" with nothing. The neighbour table does carry a link column, but its first
line never says a link is down, a down NIC nobody uses reads the same as a lost uplink, and no error count was read
anywhere (GSS runbooks "Nic Down" and "NIC Errors").

What is read, all of it read-only:
  - each host's physical NICs (config.network.pnic): link speed and duplex -- no linkSpeed means no link;
  - which standard switch, distributed switch or NSX switch uses each one (config.network.vswitch / proxySwitch /
    opaqueSwitch), so a down NIC is told apart from an unused one and the uplinks left on that switch are counted;
  - the host's real-time network counters per vmnic (PerformanceManager, group "net": errorsRx, errorsTx,
    droppedRx, droppedTx), summed over the samples the host still holds -- about the last hour.

What is NOT in these values, and the first line says so when asked: a count since boot (the real-time samples go
back an hour), and CRC errors apart from the other receive errors (that split is the driver's own statistics, read
on the host with `esxcli network nic stats get`).

물리 NIC 상태. 링크·소속 가상 스위치·최근 1시간 오류/드롭 수. 누적값과 CRC 구분은 이 값에 없다.
"""
from __future__ import annotations

import functools
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger("vcenter_mcp.pnic_health")

Row = Dict[str, Any]

HOST_PROPS = ["name", "runtime.connectionState", "config.network.pnic", "config.network.vswitch",
              "config.network.proxySwitch", "config.network.opaqueSwitch"]
# The four counters of the "net" group the runbook reads, as (vSphere counter name, column).
COUNTERS = (("errorsRx", "rx_errors"), ("errorsTx", "tx_errors"), ("droppedRx", "rx_drops"), ("droppedTx", "tx_drops"))
REALTIME_SECONDS = 20          # a host's real-time sample interval
MAX_SAMPLES = 180              # the hour of real-time samples a host keeps
PERF_BATCH = 40                # hosts per QueryPerf call
UNREAD = "읽지 못함"
STATE_KO = {"disconnected": "연결 끊김", "notResponding": "응답 없음"}


# --------------------------------------------------------------- collect
def _attr(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        obj = getattr(obj, part, None)
    return obj


def counter_ids(perf_manager: Any) -> Dict[int, str]:
    """The ids this vCenter gives the four counters (they differ between vCenters): {id: column}."""
    wanted = dict(COUNTERS)
    ids: Dict[int, str] = {}
    for c in (_attr(perf_manager, "perfCounter") or []):
        name = str(_attr(c, "nameInfo", "key") or "")
        if (str(_attr(c, "groupInfo", "key") or "") == "net" and name in wanted
                and str(_attr(c, "rollupType") or "") == "summation"):
            try:
                ids[int(_attr(c, "key"))] = wanted[name]
            except (TypeError, ValueError):
                continue
    return ids


def read_series(metrics: Sequence[Any], ids: Dict[int, str]) -> Dict[str, Tuple[Dict[str, Dict[str, int]], int]]:
    """QueryPerf's answer as {host moid: ({vmnic: {column: sum}}, minutes covered)}.

    A sample the host did not take comes back as -1 and is left out of the sum. The instance "" is the host's total
    over every NIC and is not a NIC.
    """
    out: Dict[str, Tuple[Dict[str, Dict[str, int]], int]] = {}
    for m in metrics or []:
        moid = str(_attr(m, "entity", "_moId") or "")
        per_nic: Dict[str, Dict[str, int]] = {}
        samples = len(_attr(m, "sampleInfo") or [])
        for series in (_attr(m, "value") or []):
            column = ids.get(_attr(series, "id", "counterId"))
            nic = str(_attr(series, "id", "instance") or "")
            values = list(_attr(series, "value") or [])
            if not column or not nic:
                continue
            samples = max(samples, len(values))
            per_nic.setdefault(nic, {})[column] = sum(int(v) for v in values if isinstance(v, int) and v > 0)
        out[moid] = (per_nic, round(samples * REALTIME_SECONDS / 60))
    return out


def query_counters(si: Any, vim: Any, moids: Sequence[str]) -> Tuple[Dict[str, Tuple[Dict[str, Dict[str, int]], int]],
                                                                    Dict[str, str]]:
    """The four counters of every vmnic on the hosts given, and why a host has none.

    Hosts are asked in batches; when a batch is refused (one host in it cannot answer) its hosts are asked one by
    one, so one bad host costs its own row and not the batch's.

    Returns:
        (read_series result, {moid: error text}).
    """
    errors: Dict[str, str] = {}
    try:
        manager = si.RetrieveContent().perfManager
        ids = counter_ids(manager)
    except Exception as exc:                    # noqa: BLE001
        return {}, {m: f"{type(exc).__name__}" for m in moids}
    if not ids:
        return {}, {m: "this vCenter lists no net error counters" for m in moids}

    def specs(batch: Sequence[str]) -> List[Any]:
        return [vim.PerformanceManager.QuerySpec(
            entity=vim.HostSystem(moid, getattr(si, "_stub", None)),
            metricId=[vim.PerformanceManager.MetricId(counterId=cid, instance="*") for cid in ids],
            intervalId=REALTIME_SECONDS, maxSample=MAX_SAMPLES) for moid in batch]

    found: Dict[str, Tuple[Dict[str, Dict[str, int]], int]] = {}
    moids = list(moids)
    for start in range(0, len(moids), PERF_BATCH):
        batch = moids[start:start + PERF_BATCH]
        try:
            found.update(read_series(manager.QueryPerf(querySpec=specs(batch)), ids))
            continue
        except Exception as exc:                # noqa: BLE001
            log.info("pnic health: QueryPerf refused a batch of %d (%s); asking host by host", len(batch), exc)
        for moid in batch:
            try:
                found.update(read_series(manager.QueryPerf(querySpec=specs([moid])), ids))
            except Exception as exc:            # noqa: BLE001
                errors[moid] = type(exc).__name__ + (f": {getattr(exc, 'msg', '')}" if getattr(exc, "msg", "") else "")
    for moid in moids:
        if moid not in found and moid not in errors:
            errors[moid] = "no samples returned"
    return found, errors


def raw_rows(host: str, pnics: Sequence[Any], uses: Dict[str, List[Row]],
             counters: Optional[Dict[str, Dict[str, int]]] = None, window: Optional[int] = None,
             counter_error: str = "") -> List[Row]:
    """One plain row per vmnic of one host.

    Args:
        uses: physical.host_uses' answer, {vmnic: [{"kind", "switch", ...}]}.
        counters: {vmnic: {column: sum}} when the counters were read; None when they were not.
    """
    rows = []
    for p in pnics or []:
        dev = str(_attr(p, "device") or "")
        speed = _attr(p, "linkSpeed", "speedMb")
        rows.append({"host": host, "vmnic": dev,
                     "speed_mb": speed if isinstance(speed, int) and speed > 0 else None,
                     "duplex": _attr(p, "linkSpeed", "duplex"), "driver": str(_attr(p, "driver") or ""),
                     "switches": [str(u.get("switch") or "") for u in (uses.get(dev) or [])],
                     "counters": None if counters is None else dict(counters.get(dev) or {}),
                     "window": window, "counter_error": counter_error})
    return rows


def collect_blocking(client: Any, si: Any, vim: Any) -> List[Row]:
    """Every host's physical NICs with their link, their switch and their error counts.

    One property sweep over the hosts and one QueryPerf per batch of connected hosts. A host vCenter holds no network
    configuration for (disconnected) keeps a row that says so.
    """
    from .physical import host_uses
    hosts = client._collect_blocking(si, vim.HostSystem, HOST_PROPS)
    connected = [str(h.get("_moid") or "") for h in hosts
                 if str(h.get("runtime.connectionState") or "connected") == "connected" and h.get("_moid")]
    found, errors = query_counters(si, vim, connected) if connected else ({}, {})
    rows: List[Row] = []
    for h in hosts:
        name, moid = str(h.get("name") or ""), str(h.get("_moid") or "")
        state = str(h.get("runtime.connectionState") or "")
        pnics = h.get("config.network.pnic")
        if pnics is None:
            rows.append({"host": name, "error": f"호스트 {STATE_KO.get(state, state or '네트워크 정보 없음')}"})
            continue
        uses = host_uses(list(pnics), list(h.get("config.network.vswitch") or []),
                         list(h.get("config.network.proxySwitch") or []),
                         list(h.get("config.network.opaqueSwitch") or []), {})
        counters, window = found.get(moid, (None, None))
        why = "" if counters is not None else (errors.get(moid) or f"호스트 {STATE_KO.get(state, state or '미연결')}")
        rows.extend(raw_rows(name, list(pnics), uses, counters, window, why))
    return rows


# --------------------------------------------------------------- shape
def _nic_order(dev: str) -> Tuple[int, str]:
    m = re.search(r"(\d+)$", dev or "")
    return (int(m.group(1)) if m else 9999, dev or "")


def _short(host: Any) -> str:
    return str(host or "").split(".")[0]


def _link(r: Row) -> str:
    mb = r.get("speed_mb")
    if not mb:
        return "down"
    text = f"{mb // 1000} Gb" if mb >= 1000 and mb % 1000 == 0 else (f"{mb / 1000:g} Gb" if mb >= 1000 else f"{mb} Mb")
    return text + (" half" if r.get("duplex") is False else "")


def shape(rows: List[Row]) -> List[Row]:
    """One row per (host, vmnic): link, the virtual switch it serves, the four counts and one status cell.

    ❗ marks a NIC a switch uses whose link is down (with the uplinks that switch has left on that host), a half-duplex
    link, and any error or drop count above zero (drops were a number without a mark at first; marked at dev-A's
    request, 2026-11-21). A down NIC no switch uses is "미사용" without a mark. Counter cells are "" when the counters
    were not read -- not 0. Link trouble and errors first, then drops alone, then the rest by host and vmnic number.
    """
    # Uplinks with a link, per (host, switch): what a lost one leaves.
    alive: Dict[Tuple[str, str], int] = {}
    for r in rows:
        if r.get("error"):
            continue
        for sw in r.get("switches") or []:
            alive[(r.get("host") or "", sw)] = alive.get((r.get("host") or "", sw), 0) + (1 if r.get("speed_mb") else 0)
    out = []
    for r in rows:
        host = r.get("host") or ""
        if r.get("error"):
            out.append({"host": host, "vmnic": "", "link": "", "vswitch": "", "rx_errors": "", "tx_errors": "",
                        "rx_drops": "", "tx_drops": "", "driver": "", "status": f"{UNREAD}: {r['error']}"[:90]})
            continue
        switches = [s for s in (r.get("switches") or []) if s]
        counters = r.get("counters")
        cell = {col: ("" if counters is None or col not in counters else counters[col]) for _, col in COUNTERS}
        parts: List[str] = []
        if not r.get("speed_mb"):
            if switches:
                left = min(alive.get((host, s), 0) for s in switches)
                parts.append(f"❗ 링크 끊김 · {', '.join(switches)} 남은 업링크 "
                             + (f"{left}개" if left else "없음"))
            else:
                parts.append("링크 없음(미사용)")
        elif r.get("duplex") is False:
            parts.append("❗ 반이중(half duplex)")
        errs, drops = _count_text(cell, _ERROR_COLUMNS), _count_text(cell, _DROP_COLUMNS)
        if errs:
            parts.append(errs if any(p.startswith("❗") for p in parts) else f"❗ {errs}")
        if drops:
            parts.append(drops if any(p.startswith("❗") for p in parts) else f"❗ {drops}")
        if not parts:
            # A NIC the host gave no counts for is not a NIC with zero errors: only what was read is said.
            parts.append("정상" if any(v != "" for v in cell.values()) else "링크 정상(오류 수 읽지 못함)")
        out.append({"host": host, "vmnic": r.get("vmnic") or "", "link": _link(r),
                    "vswitch": ", ".join(switches) or "-", **cell, "driver": r.get("driver") or "",
                    "status": " · ".join(parts)})
    out.sort(key=lambda x: (2 if not str(x["status"]).startswith(("❗", UNREAD))
                            else 1 if str(x["status"]).startswith(("❗ 수신 드롭", "❗ 송신 드롭")) else 0,
                            x["host"], _nic_order(x["vmnic"])))
    return out


def _is_unread(r: Row) -> bool:
    return str(r.get("status") or "").startswith(UNREAD)


_ERROR_COLUMNS = (("수신 오류", "rx_errors"), ("송신 오류", "tx_errors"))
_DROP_COLUMNS = (("수신 드롭", "rx_drops"), ("송신 드롭", "tx_drops"))


def _count_text(r: Row, columns: Sequence[Tuple[str, str]]) -> str:
    """"수신 오류 312건" for the counts above zero in these columns; "" when none."""
    return ", ".join(f"{label} {r[col]:,}건" for label, col in columns if isinstance(r.get(col), int) and r[col] > 0)


def _has_counts(r: Row) -> bool:
    return any(r.get(col) != "" for _, col in COUNTERS)


def window_of(raw: Sequence[Row]) -> Optional[int]:
    """Minutes the counts cover, from the collector's rows: the shortest any host answered with."""
    spans = [r.get("window") for r in raw or [] if isinstance(r, dict) and isinstance(r.get("window"), int) and r["window"] > 0]
    return min(spans) if spans else None


def counts(rows: List[Row]) -> Dict[str, Any]:
    """What the first line says of shaped rows."""
    read = [r for r in rows if not _is_unread(r)]
    status = lambda r: str(r.get("status") or "")                      # noqa: E731
    return {"nics": len(read), "hosts": len({r.get("host") for r in read}),
            "down": len([r for r in read if "링크 끊김" in status(r)]),
            "down_no_uplink_left": len([r for r in read if "남은 업링크 없음" in status(r)]),
            "unused_down": len([r for r in read if "미사용" in status(r)]),
            "half_duplex": len([r for r in read if "반이중" in status(r)]),
            "with_errors": len([r for r in read if _count_text(r, _ERROR_COLUMNS)]),
            "with_drops": len([r for r in read if _count_text(r, _DROP_COLUMNS)]),
            # A host is "not counted" when none of its NICs has a count; one NIC without a series (a NIC with no
            # link often has none) does not make the host unread.
            "counters_unread": sorted({str(r.get("host") or "") for r in read}
                                      - {str(r.get("host") or "") for r in read if _has_counts(r)}),
            "unread": sorted({str(r.get("host") or "") for r in rows if _is_unread(r)})}


def summary(rows: List[Row]) -> Dict[str, Any]:
    return counts(rows)


_ONE_NIC = re.compile(r"(?<![a-z0-9])vmnic\d+(?![a-z0-9])", re.I)


def refine(rows: List[Row], request: str) -> List[Row]:
    """"esx08 vmnic1 rx errors": the NICs the sentence names by number, when the table has them."""
    asked = {m.group(0).lower() for m in _ONE_NIC.finditer(request or "")}
    kept = [r for r in rows if str(r.get("vmnic") or "").lower() in asked]
    return kept if asked and kept else rows


_CRC_SAID = re.compile(r"(?<![a-z])(?:crc|fcs)(?![a-z])", re.I)
_TOTAL_SAID = re.compile(r"누적|부팅\s*(?:이후|후)|전체\s*기간|since\s+boot|(?<![a-z])(?:total|cumulative|lifetime)(?![a-z])", re.I)
_REDUNDANCY_SAID = re.compile(r"이중화|redundan|단일\s*업링크|single\s+uplink", re.I)


# A period the sentence names ("최근 7일", "지난 24시간", "어제") and a question about the past ("다운된 적 있어?",
# "플랩 있어?", "언제 끊겼어?"). The link is the link now and the counts are the real-time samples (about an hour):
# neither is the week or the history that was asked, and the first line says so before anything else (Q775-1).
# One part of a period: a number and its unit. Hours also as a decimal or with a half ("1.5시간", "1시간 반") -- the hour
# is where the real-time samples end, so what is said around it decides the answer. "일반"·"일부" are no days.
# Where a length said in Korean ends: at the end of its word, or after what a length is said with ("동안", "째", "쯤",
# "전") and a particle. A word that goes on is another word: "1시간 반드시 확인"·"반복된"·"반영해서" say no half hour and
# "두 주요 업링크"·"세 주기" no weeks -- read as lengths, an hour the samples cover was answered "물은 기간(1시간 반)의
# 값은 … 없음" (Q787-1, Q787-4). An ending this does not know leaves the length unread, which is main's answer.
# "About" after a length: "두 시간쯤", "1시간 반 정도". One list for where a length ends and for the point in the past
# ("두 시간쯤 전", _AGO): in the first alone, "두 시간쯤 전 다운됐어?" was a length of two hours (Q787r2-1).
_ABOUT = r"쯤|정도|가량|남짓"
_LENGTH_ENDS = (r"(?=(?:동안|간|만|째|전|이상|이내|넘게|여|내|안|치|" + _ABOUT + r")?"
                r"(?:에는|에도|에|은|는|이나|이|가|을|를|의|도|까지)?(?![가-힣]))")
_HALF = r"(?P<half>\s*반" + _LENGTH_ENDS + r")"
_PERIOD = re.compile(r"(?<![a-z0-9.])(?:(?P<hn>\d+(?:\.\d+)?)\s*(?P<hu>시간|hours?|hrs?|h)" + _HALF + r"?"
                     r"|(?P<n>\d+)\s*(?P<u>분|일|주|개월|달|년|minutes?|mins?|days?|weeks?|months?|years?|[dw]))"
                     r"(?![a-z부반])", re.I)
# The same in Korean numerals, for the units they are said with: "한 시간 반", "두 시간", "세 달", "두 주일".
_KO_NUMBER = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_KO_COUNT = r"(?<![가-힣0-9])(?:" + "|".join(_KO_NUMBER) + r")"
_PERIOD_KO = re.compile(r"(?P<k>" + _KO_COUNT + r")\s*(?P<u>시간|주일|주|달)(?:" + _HALF + r"|" + _LENGTH_ENDS + r")")
# Minutes said after hours in letters ("1h 30m", "1h30min"). A bare "30m" is no period, nor is "1h 100M": "100M" is a
# link speed.
_PERIOD_M_AFTER_H = re.compile(r"(?<=\dh)\s*(?P<n>\d{1,2})\s*m(?:in(?:ute)?s?)?(?![a-z0-9])", re.I)
_PERIOD_MINUTES = (("분", 1), ("min", 1), ("시간", 60), ("hour", 60), ("hr", 60), ("일", 1440), ("day", 1440),
                   ("주", 10080), ("week", 10080), ("개월", 43200), ("달", 43200), ("month", 43200),
                   ("년", 525600), ("year", 525600), ("h", 60), ("d", 1440), ("w", 10080))
# A length said in a word ("이틀간", "일주일 동안", "한 달간", "주말 동안"): always longer than the hour the counts cover.
_PERIOD_NAMED = re.compile(r"하루|하룻|이틀|사흘|나흘|닷새|엿새|일주일|한\s*주|보름|한\s*달|반나절|주말|며칠|weekend"
                           # "몇 시간 동안": more than one, so more than the hour of samples.
                           r"|몇\s*(?:시간|주|달|개월|년)|(?<![a-z])(?:several|a\s+few)\s+(?:hours|days|weeks|months)(?![a-z])"
                           r"|past\s+(?:week|month|night|day)", re.I)
_PERIOD_WORD = re.compile(r"어젯밤|어제|그제|그저께|오늘|간밤|새벽|지난\s*(?:주말|주|달|밤)|이번\s*(?:주|달)|금주|작년|yesterday|today|tonight"
                          r"|this\s+(?:morning|afternoon|evening)"
                          r"|last\s+(?:week|month|night)|this\s+(?:week|month)", re.I)
_HISTORY_SAID = re.compile(r"(?<!누)적\s*(?:이|은|도)?\s*(?:있|없)|플랩|플래핑|flap|이력|히스토리|history|언제"
                           r"|(?<![a-z])when(?![a-z])|끊겼다\s*붙|오르락"
                           # How often ("자주 끊겨?", "간헐적으로", "keeps dropping") and the pluperfect ("끊겼었어?").
                           r"|자주|계속|간헐|수시로|가끔|종종|한동안|intermittent|sporadic|keeps?\s+(?:going|dropping|flapping)"
                           r"|(?<![a-z])ever(?![a-z])"
                           , re.I)
# A point in the past: "어젯밤 끊겼어?", "새벽 2시에 다운됐어?", "10분 전에 다운됐어?", "방금 다운됐어?", "마지막으로 다운된
# 시각". The link read is the link now -- it may have come back since -- so these are history however near the point is
# (Q775r2-1). A bare "다운됐어?" with no such word is read as "is it down", as before.
# "2시간 전", "1시간 30분 전", "1시간 반 전" -- and the hours in Korean numerals, as _PERIOD_KO reads them: "두 시간 전
# 다운됐어?" is the point "2시간 전" is, not a length of two hours (Q787-3). So is "두 시간쯤 전"·"두 시간여 전"·"두 시간
# 정도 전에" (Q787r2-1·2). "전체"·"전부"·"전혀" are no "전": "최근 7일 전체 호스트" is the week, "두 시간 전혀 없어?" the two
# hours ("전부터" is a length as before). Every unit a length is read in is a point with "전" after it: with the weeks and
# months left out, "두 주 전 다운됐어?" was the length the Korean numerals now read. "이전" is "전" said in full: "두 시간
# 이전에 끊겼어?" named the point as "(두 시간)", and "두 시간 이전 다운됐어?" was a length ("이전부터" is one, as "전부터").
_HOURS_SAID = r"(?:\d+|" + _KO_COUNT + r")\s*시간"
_AGO = (r"(?:(?:\d+\s*일|" + _HOURS_SAID + r")\s*)?(?:\d+\s*(?:분|일|주|개월|달|년)|" + _HOURS_SAID
        + r"|" + _KO_COUNT + r"\s*(?:주일|주|달))(?:\s*반)?"
        r"(?:여|\s*(?:" + _ABOUT + r"))?\s*(?:이전|전)(?![부체혀])")
_DATE = (r"\d{1,2}\s*월\s*\d{1,2}\s*일|(?<![0-9a-z./])\d{1,2}/\d{1,2}(?![0-9a-z/])"
         r"|(?<![0-9a-z.-])\d{4}-\d{1,2}-\d{1,2}(?![0-9a-z-])")
_PAST_POINT = re.compile(r"어젯밤|어제\s*(?:밤|저녁|아침|오전|오후|새벽)|지난\s*밤|간밤|밤\s*사이|새벽|아침에|저녁에|점심|야간|심야"
                         r"|(?:업무|근무)\s*시간|" + _DATE +
                         r""
                         r"|(?:오전|오후|밤)\s*\d{1,2}\s*시|\d{1,2}\s*시(?!간)\s*(?:에|쯤|경)"
                         r"|\d{1,2}:\d{2}|" + _AGO + r"|전에|방금|아까|조금\s*전|마지막으로|마지막\s*(?:다운|끊)"
                         r"|[월화수목금토일]요일|(?<![a-z])(?:ago|earlier|overnight)(?![a-z])|last\s+night"
                         r"|this\s+(?:morning|afternoon|evening)|(?<![a-z0-9])\d{1,2}\s*(?:am|pm)(?![a-z])"
                         r"|(?<![a-z])(?:mon|tues|wednes|thurs|fri|satur|sun)day(?![a-z])", re.I)
_WHEN_SAID = re.compile(_DATE + r"|밤\s*사이|earlier\s+today|this\s+(?:morning|afternoon|evening)|어젯밤|어제\s*(?:밤|저녁|아침|오전|오후|새벽)|[월화수목금토일]요일\s*(?:밤|저녁|아침|오전|오후|새벽)?|점심|야간|심야|(?:업무|근무)\s*시간|지난\s*밤|간밤|(?:새벽|오전|오후|밤)\s*\d{1,2}\s*시|새벽|\d{1,2}\s*시(?!간)|\d{1,2}:\d{2}"
                        r"|" + _AGO + r"|방금|아까|조금\s*전|last\s+night|overnight", re.I)
NOW_ONLY = "(끊겼다 붙은 이력은 이 값에 없음)"
# The sentence itself asks about now: "지금은" answers it, and the note beside it is not needed (Q775r4-3).
_NOW_SAID = re.compile(r"지금|현재|(?<![a-z])(?:now|currently)(?![a-z])", re.I)
_DUPLEX_SAID = re.compile(r"반이중|듀플렉스|(?<![a-z])duplex(?![a-z])", re.I)


# What asks for the counts themselves, with no "보여줘" or "있어?": a counter by its name, one NIC by its number, a
# period. "vmnic 링크가 간헐적으로 끊겨" and a bare "nic errors" have none of these: a symptom told, the article's with the
# documents loaded, as before. An English "show …" is not one either: "show hosts NIC errors" is the article's on main
# (test_followups_655_batch), and stays so.
_VALUES_ASKED = re.compile(r"카운터|누적|통계|건수|몇\s*건|(?<![a-z])(?:counters?|stat(?:s|istics)?|rx|tx)(?![a-z])"
                           r"|(?<![a-z0-9])vmnic\d+(?![a-z0-9])"
                           # Which has the most: a ranking is asked of the counts ("vmnic 드롭 많은 순서대로").
                           r"|가장|제일|순서대로|순으로|많은\s*순|(?<![a-z])(?:top|most)(?![a-z])", re.I)


def asks_values(request: str) -> bool:
    """"물리 NIC 오류 카운터", "esx08 vmnic2 rx errors", "최근 7일 NIC 오류": the counts are asked for, not a symptom
    told."""
    text = request or ""
    return bool((_VALUES_ASKED.search(text) or _PERIOD.search(text) or _PERIOD_KO.search(text) or _PERIOD_NAMED.search(text)
                 or _PERIOD_WORD.search(text))
                and not _NIC_NOT.search(text))


# The words of its own this table takes a sentence from the documents with (vim_client.state_ask_beats_kb): what it
# reads, its counts and the periods asked_period reads. The states and the ways of asking are the sweeps' common ones
# (vim_client._SWEEP_ASKED_WITH, with every ending a state is asked in). A word missing here costs nothing: the
# sentence stays where main put it.
_OWNED = re.compile(
    r"p?nics?|vmnic|물리|physical|업링크|uplinks?|랜카드|랜|카드|닉|네트워크|network|어댑터|adapters?|cards?|호스트|hosts?|esxi?"
    r"|링크|link|패킷|packets?|rx|tx|수신|송신|이중화|반이중|듀플렉스|duplex"
    r"|down|status|state|health|healthy|failed"
    r"|에러|오류|errors?|crc|fcs|드롭|드랍|drops?|dropped|유실|손실|폐기|discards?|카운터|counters?|overruns?"
    r"|누적|통계|stats?|statistics|건수|건|값"
    # A period and the past, in the words asked_period and the history note read.
    r"|지난|이번|한|두|세|네|반|몇|시간|주|달|주간|야간|심야|업무|근무|several|few|this|weeks?|months?|nights?|days?|hours?|hrs?|minutes?|mins?|years?"
    r"|이력|히스토리|history|플랩|플래핑|flap(?:ping|s)?|언제", re.I)


def knows(word: str) -> bool:
    """Whether `word` is one this table is asked with (see _OWNED)."""
    return bool(_OWNED.fullmatch(word) or _PERIOD_NAMED.search(word) or _PERIOD_WORD.search(word))


def asked_period(request: str, window: Optional[int] = None) -> str:
    """"7일" for "최근 7일 NIC 오류" -- the period the sentence names when it is longer than what the counts cover;
    "" for none or one inside the window ("최근 30분")."""
    text = request or ""
    covered = window or 60
    for minutes, said in _periods(text):
        if minutes > covered:
            return said
    word = _PERIOD_NAMED.search(text) or _PERIOD_WORD.search(text)
    return re.sub(r"\s+", " ", word.group(0)) if word else ""


def _periods(text: str) -> List[Tuple[float, str]]:
    """Every period the sentence says in numbers, as (minutes, the words): parts said one after another are one period
    -- "1시간 30분" is ninety minutes. Read part by part it was two periods of an hour at most, and a question about
    ninety minutes was answered with the hour of samples and no word that it was less than asked (#786, the boundary
    the gateway sends a host's NIC drops by)."""
    parts: List[Tuple[int, int, float, str]] = []
    for m in _PERIOD.finditer(text):
        if m.group("hn"):
            minutes = float(m.group("hn")) * 60 + (30 if m.group("half") else 0)
            unit = m.group("hu")
        else:
            unit = m.group("u")
            per = next((n for word, n in _PERIOD_MINUTES if unit.lower().startswith(word)), 0)
            minutes = int(m.group("n")) * per
        said = m.group(0)
        if re.search(r"[가-힣]", unit):
            said = re.sub(r"\s+", "", said).replace("반", " 반") if m.group("half") else re.sub(r"\s+", "", said)
        parts.append((m.start(), m.end(), minutes, said))
    for m in _PERIOD_KO.finditer(text):
        per = next(n for word, n in _PERIOD_MINUTES if m.group("u").startswith(word))
        minutes = _KO_NUMBER[m.group("k")] * per + (per / 2 if m.group("half") else 0)
        parts.append((m.start(), m.end(), minutes, re.sub(r"\s+", " ", m.group(0))))
    for m in _PERIOD_M_AFTER_H.finditer(text):
        parts.append((m.start(), m.end(), int(m.group("n")), m.group(0).strip()))
    out: List[Tuple[float, str]] = []
    last_end = None
    for start, end, minutes, said in sorted(parts):
        if last_end is not None and start < last_end:
            # The same words read by two of the patterns are one part: "1h 30min" was counted as two hours, the
            # "30min" once after the hour and once on its own (Q787-2).
            continue
        if last_end is not None and not text[last_end:start].strip():
            out[-1] = (out[-1][0] + minutes, f"{out[-1][1]} {said}")
        else:
            out.append((minutes, said))
        last_end = end
    return out


def asks_history(request: str) -> bool:
    """"vmnic 다운된 적 있어?", "vmnic 링크 플랩 있어?", "언제 끊겼어?": what happened, not what is."""
    return bool(_HISTORY_SAID.search(request or "") or _PAST_POINT.search(request or "") or _pluperfect(request or ""))


def _pluperfect(text: str) -> bool:
    """"끊겼었어?", "다운됐었나?": a past-tense syllable (one that ends in ㅆ) with 었 after it -- what was, and is not
    asked of now. "다운됐어?" alone has no 었 after it and stays "is it down"; "있었어?" is the plain past of 있다."""
    for i in range(1, len(text)):
        before = ord(text[i - 1]) - 0xAC00
        if text[i] == "었" and text[i - 1] not in "있없" and 0 <= before < 11172 and before % 28 == 20:
            return True
    return False


def have_now(span: str) -> str:
    return f"링크는 지금 상태, 오류·드롭 수는 {span} 합계"


def _shorter_period(request: str, window: Optional[int]) -> str:
    """"30분" for "최근 30분 NIC 드롭": the last N minutes said as drop_window takes them (_times), shorter than the
    samples cover; "" for none. Read with this module's own phrases, not _PERIOD's groups (#787 renames those)."""
    for _, minutes, _ in _times(request):
        if 0 < minutes < (window or 60):
            return f"{minutes}분"
    return ""


def _not_these_values(request: str, span: str, window: Optional[int], counted: bool) -> str:
    """The sentence that goes first when the question is about a longer period or about the past."""
    period, past = asked_period(request, window), asks_history(request)
    if not period and not past:
        shorter = _shorter_period(request, window)
        # "최근 30분": the samples are not cut at the half hour, and the answer says so rather than give the hour's sum as
        # the half hour's (R786-6). Said only of the counts: the link is the link now whatever was asked.
        return f"물은 {shorter}만의 값은 따로 없음 — {have_now(span)}." if shorter and counted else ""
    have = "링크는 지금 상태" + (f", 오류·드롭 수는 {span} 합계" if counted else "")
    if past:
        # The point in time as the sentence said it ("2시간 전", "어제 저녁"), before a length read from the same words.
        when = _WHEN_SAID.search(request or "")
        point = re.sub(r"\s+", " ", when.group(0)) if when else ""
        if _counts_alone(request):
            # The errors or the drops of a time past, and nothing of the link: "esx10 vmnic 1시간 이전 오류" was answered
            # "링크가 끊겼던 이력(1시간 이전)은 …. 끊긴 시각은 호스트 로그에서 확인." -- about a link nobody asked of
            # (#788 QA, a note). The counts are what is not here; with a length and no point, the period's own sentence.
            if point:
                return f"물은 때({point})의 오류·드롭 수는 이 값에 없음 — {have}."
            if not period:
                return f"지난 오류·드롭 이력은 이 값에 없음 — {have}."
        else:
            period = point or period
            return (f"링크가 끊겼던 이력{f'({period})' if period else ''}은 이 값에 없음 — {have}. "
                    "끊긴 시각은 호스트 로그에서 확인.")
    return f"물은 기간({period})의 값은 vCenter 실시간 통계에 없음 — {have}."


def _counts_alone(request: str) -> bool:
    """The sentence asks for the errors or the drops and says nothing of the link or the state ("어젯밤 vmnic 드롭
    있었어?", "NIC 에러 난 적 있어?"). A word of both ("링크 오류", "오류 문제 있었어?") is the link's, as before."""
    text = request or ""
    return bool(_NIC_COUNT_ASKED.search(text)) and not _NIC_LINK_ASKED.search(text)


def _named(rows: Sequence[Row], what, shown: int = 3) -> str:
    """"esx10 vmnic1 수신 오류 312건, ... 외 9개": the first `shown` by name; "" when none are to be named."""
    if shown <= 0:
        return ""
    named = [f"{_short(r.get('host'))} {r.get('vmnic')}" + (f" {what(r)}" if what(r) else "") for r in rows[:shown]]
    return "(" + ", ".join(named) + (f" 외 {len(rows) - len(named)}개" if len(rows) > len(named) else "") + ")"


def headline(rows: List[Row], name: str = "", request: str = "", window: Optional[int] = None,
             room: Optional[int] = None) -> str:
    """The first line over the NIC table: how many NICs of how many hosts, which links are down and what that leaves,
    which NICs counted errors or drops and over how long -- and what these values cannot say when it was asked.

    `room` is how many characters the line may take. Over it, the NICs are named one per kind instead of three, then
    counted without names and the closing notes said short: under a small cap the line alone was longer than the
    answer may be (40 hosts, cap 1000 -> 1030; Q775-5). The counts and what was not read are never given up.
    """
    line = ""
    for shown, brief in ((3, False), (1, False), (0, True)):
        line = _headline(rows, request, window, shown, brief)
        if room is None or len(line) <= room:
            break
    return line


def _headline(rows: List[Row], request: str, window: Optional[int], shown: int, brief: bool) -> str:
    c = counts(rows)
    unread = [_short(h) for h in c["unread"]]
    if not c["nics"]:
        return (f"물리 NIC 을 읽지 못함 — 호스트 {len(unread)}대({', '.join(unread)})." if unread
                else "물리 NIC 이 없습니다.")
    read = [r for r in rows if not _is_unread(r)]
    hosts = sorted({str(r.get("host") or "") for r in read})
    lead = (f"{hosts[0]}: 물리 NIC {c['nics']}개 — " if len(hosts) == 1
            else f"물리 NIC {c['nics']}개(호스트 {c['hosts']}대) — ")
    status = lambda r: str(r.get("status") or "")                      # noqa: E731
    # Whether the sentence that goes in front says "링크가 끊겼던 이력은 이 값에 없음" (_not_these_values, below).
    told = asks_history(request)
    down = [r for r in read if "링크 끊김" in status(r)]
    half = [r for r in read if "반이중" in status(r)]
    bits: List[str] = []
    if down:
        bits.append(f"❗ 링크 끊김 {len(down)}개"
                    + _named(down, lambda r: status(r).split(" · ")[1] if " · " in status(r) else "", shown))
    else:
        used = [r for r in read if r.get("vswitch") not in ("", "-", None)]
        # "지금은": the link is read as it is now, and the line says so itself. Three rounds of adding the words a
        # question about the past may use left some out each time, and "링크 모두 정상" then read as "it did not go
        # down" -- a flapping link is up when it is asked about (Q775r3-1). With the tense in the line, a question
        # this reader does not recognise as one about the past is still not answered with more than "now".
        # The note beside it is said once: not when the sentence in front already says the history is not here, and
        # not when the question is about now (Q775r4-3). "지금은" itself is never given up.
        note = "" if (brief or told or _NOW_SAID.search(request or "")) else NOW_ONLY
        bits.append(("가상 스위치가 쓰는 NIC 링크 지금은 " + ("정상" if len(used) == 1 else "모두 정상") + note) if used
                    else "가상 스위치가 쓰는 NIC 없음")
    if half:
        bits.append(f"❗ 반이중 {len(half)}개" + _named(half, lambda r: r.get('link') or '', shown))
    elif _DUPLEX_SAID.search(request or ""):
        # Asked and none: said, as "업링크가 하나뿐인 스위치는 없음" is -- a NIC without a link has no duplex to read.
        linked = len([r for r in read if r.get("link") not in ("", "down", None)])
        bits.append(f"반이중 NIC 없음(링크가 있는 {linked}개 기준)")
    span = f"최근 {window}분" if window else "최근 약 1시간"
    counted = [r for r in read if _has_counts(r)]
    if counted:
        errs = [r for r in read if _count_text(r, _ERROR_COLUMNS)]
        drops = [r for r in read if _count_text(r, _DROP_COLUMNS)]
        if errs:
            bits.append(f"❗ {span} 오류 있는 NIC {len(errs)}개" + _named(errs, lambda r: _count_text(r, _ERROR_COLUMNS), shown))
        else:
            bits.append(f"{span} 오류 없음" if drops else f"{span} 오류·드롭 없음")
        if drops:
            bits.append(f"❗ 드롭 있는 NIC {len(drops)}개" + _named(drops, lambda r: _count_text(r, _DROP_COLUMNS), shown))
    line = lead + " · ".join(bits) + "."
    first = _not_these_values(request, span, window, bool(counted))
    if first:
        line = first + " " + line
    if c["unused_down"]:
        line += f" 어느 스위치도 쓰지 않는 NIC {c['unused_down']}개는 링크 없음(미사용)."
    blind = [_short(h) for h in c["counters_unread"]]
    if blind and not counted:
        line += " 오류·드롭 수는 읽지 못함(링크 상태만)."
    elif blind:
        line += f" 오류·드롭 수를 읽지 못한 호스트 {len(blind)}대" + ("." if brief else f"({', '.join(blind[:4])}).")
    if _REDUNDANCY_SAID.search(request or "") and not _ONE_NIC.search(request or ""):
        # A switch with one uplink has nothing to lose a link to: said when redundancy is the question.
        per: Dict[Tuple[str, str], int] = {}
        for r in read:
            for sw in str(r.get("vswitch") or "").split(", "):
                if sw and sw != "-":
                    per[(str(r.get("host") or ""), sw)] = per.get((str(r.get("host") or ""), sw), 0) + 1
        single = sorted(f"{_short(h)} {sw}" for (h, sw), n in per.items() if n == 1)
        line += (" 업링크가 하나뿐인 스위치는 없음." if not single
                 else f" 업링크가 하나뿐인 스위치 {len(single)}개" + ("." if brief else f"({', '.join(single[:4])})."))
    asked = {m.group(0).lower() for m in _ONE_NIC.finditer(request or "")}
    missing = sorted(asked - {str(r.get("vmnic") or "").lower() for r in read}, key=_nic_order)
    if missing:
        # "esx08 vmnic2 rx errors" on a host with two NICs: the table is every NIC, and the line says why.
        line += f" 물은 {', '.join(missing)} 은 없어 전체 NIC 을 표시."
    if unread:
        line += f" 읽지 못한 호스트 {len(unread)}대" + ("." if brief else f"({', '.join(unread)}).")
    if _CRC_SAID.search(request or ""):
        line += (" CRC 오류만 따로 센 값은 없음(수신 오류 합계만 읽음)." if brief else
                 " CRC 오류만 따로 센 값은 vCenter 성능 통계에 없음(수신 오류 합계만 읽음) — 구분은 호스트에서 "
                 "`esxcli network nic stats get -n <vmnic>`.")
    if _TOTAL_SAID.search(request or "") and counted:
        line += f" 누적값 아님({span} 합계)." if brief else f" 부팅 이후 누적값은 이 값에 없음 — {span} 합계."
    return line


def room_for_headline(cap: int) -> int:
    """How long the first line may be under this cap: the rest of an answer with one table row takes about 700
    characters (keys, the header row, the cut note), and the table should keep more than that one row."""
    return max(120, min(cap - 720, int(cap * 0.3)))


def keeps_the_nic(columns: Sequence[str]) -> bool:
    """False when the fit kept the status column and gave up the vmnic one: a row then says what is wrong and not
    with which NIC (cap 1500 and a long status cell; Q775-5)."""
    return "status" not in columns or "vmnic" in columns


def with_nic_in_status(rows: Any) -> Any:
    """The same rows with the vmnic written into the status cell ("❗ vmnic1 수신 오류 312건", "vmnic0 정상"), for
    the table that has room for host and status alone."""
    def one(vmnic: Any, status: Any) -> str:
        vmnic, status = str(vmnic or ""), str(status or "")
        if not vmnic:
            return status
        return f"❗ {vmnic} {status[2:]}" if status.startswith("❗ ") else f"{vmnic} {status}"
    if isinstance(rows, dict) and isinstance(rows.get("columns"), list) and isinstance(rows.get("rows"), list):
        cols = list(rows["columns"])
        if "vmnic" not in cols or "status" not in cols:
            return rows
        v, s = cols.index("vmnic"), cols.index("status")
        return {**rows, "rows": [[(one(r[v], c) if i == s else c) for i, c in enumerate(r)] for r in rows["rows"]]}
    if isinstance(rows, list):
        return [({**r, "status": one(r.get("vmnic"), r.get("status"))} if isinstance(r, dict) else r) for r in rows]
    return rows


def chips(rows: Any, request: str = "") -> List[str]:
    """What to ask after a table with a marked NIC: which switch port it is cabled to, and that NIC's log lines.
    [] when nothing is marked (the generic follow-ups stay)."""
    listed = rows if isinstance(rows, list) else []
    marked = next((r for r in listed if isinstance(r, dict) and str(r.get("status") or "").startswith("❗")
                   and r.get("vmnic")), None)
    if marked is None:
        return []
    host = _short(marked.get("host"))
    out = [f"{host} 업링크가 어느 스위치 포트에 꽂혀 있어", f"{host} {marked.get('vmnic')} 로그 보여줘"]
    dropped = next((r for r in listed if isinstance(r, dict) and _count_text(r, _DROP_COLUMNS)), None)
    span = longer_period(request)
    if (dropped is not None and _DROP_SAID.search(request or "") and drop_window(request) == "longer"
            and asked_minutes(request) <= _CHIP_MAX_MINUTES):
        # The drops of the period asked are Operations' counters, and Operations reads one host's: the host this table
        # saw drops on, asked as Operations is (#768 G-62). The gateway sends it there; it is first because it is the
        # answer to the question the table could not answer. Only for drops asked (an error or a link asked is not a
        # drop count, R786-9), and the period is the sentence's own words, one of the few drop_window takes as longer:
        # a chip built from a length read here passed misreadings on as questions ("20일에 있었어?" -- a date -- became
        # "최근 20일", "2h30m" became "최근 2시간", R786r2-5).
        out.insert(0, f"{_short(dropped.get('host'))} 패킷 드롭 {span}")
    return out


_DROP_SAID = re.compile(r"드롭|드랍|(?<![a-z])drop(?:s|ped)?(?![a-z])", re.I)
# The longest period the chip asks for: over three days Operations reads hourly sums, and its client cuts a list at 1000
# items -- "최근 45일" and longer came back as a total of the first 1000 hours (review R786r2, (c)). Forty days is 960.
_CHIP_MAX_MINUTES = 40 * 1440


# --------------------------------------------------------------- which sentences
# The sentence asks how the physical NICs are doing now: a NIC word (NIC, vmnic, pnic, 업링크, 랜카드) and either a
# link word (링크, 다운, 끊김, 상태, 이중화) or a count word (오류, 에러, 드롭, CRC, 카운터). Not a VM's virtual NIC, not
# which switch port a NIC is cabled to (the neighbour table's, as before), not the log lines, an alarm, a chart or a
# setting, and not what the words mean, why it happened or how to fix it -- those are the documents' and the cause
# analysis's, as before.
_NIC_WORD = re.compile(r"(?<![a-z0-9])p?nics?(?![a-z])|(?<![a-z0-9])vmnic\d*(?![a-z])|업\s*링크|(?<![a-z])uplinks?(?![a-z])"
                       r"|랜\s*카드|물리\s*닉|네트워크\s*(?:어댑터|카드)|network\s+(?:adapters?|cards?)", re.I)
_NIC_PHYSICAL = re.compile(r"물리|physical|(?<![a-z0-9])vmnic\d*(?![a-z])|(?<![a-z0-9])pnics?(?![a-z])|업\s*링크"
                           r"|(?<![a-z])uplinks?(?![a-z])", re.I)
_NIC_VIRTUAL = re.compile(r"(?<![a-z])vms?(?![a-z0-9])|가상\s*(?:머신|시스템|nic|닉|어댑터)|(?<![a-z])vnics?(?![a-z])"
                          r"|vmxnet|e1000|게스트|guest", re.I)
_NIC_LINK_ASKED = re.compile(r"(?<!업)링크|(?<![a-z])link(?![a-z])|다운|(?<![a-z])down(?![a-z])|끊|죽|떨어|단절|장애"
                             r"|(?<![a-z])fail(?:ed|ure|ing)?(?![a-z])|이중화|redundan|상태|현황|헬스|정상|이상|문제"
                             r"|반이중|듀플렉스|(?<![a-z])duplex(?![a-z])"
                             r"|(?<![a-z])(?:status|state|health|healthy)(?![a-z])", re.I)
_NIC_COUNT_ASKED = re.compile(r"에러|오류|(?<![a-z])err(?:or)?s?(?![a-z])|(?<![a-z])(?:crc|fcs)(?![a-z])|드롭|드랍"
                              r"|(?<![a-z])drop(?:s|ped)?(?![a-z])|유실|손실|폐기|discards?|카운터|counters?"
                              r"|overruns?", re.I)
# A trend asked of the counts ("추세", "추이"): the table refuses it (_NIC_NOT) and drop_window reads it as a period longer
# than the real-time samples. Named once so the two cannot drift apart.
_TREND_SAID = r"추이|추세|트렌드|(?<![a-z])trends?(?![a-z])"
_NIC_NOT = re.compile(r"로그|(?<![a-z])logs?(?![a-z])|방법|절차|어떻게|해결|조치|복구|교체|설정(?!\s*(?:된|돼|되어))|구성|변경|바꾸|추가|삭제|제거"
                      r"|원인|이유|왜|(?<![a-z])(?:why|cause|how|fix|resolve|configure|replace)(?![a-z])"
                      r"|뭐야|무엇|뜻|의미|이란|차이|개념|설명|(?<![a-z])(?:what\s+is|meaning|difference)(?![a-z])"
                      r"|(?<![a-z])kbs?(?![a-z])|문서|가이드|guide|정책|policy|티밍|teaming|페일오버|failover|(?<![a-z])mtu(?![a-z])"
                      # What losing one would do, and what to do then, are document questions.
                      r"|영향|impact|(?:되|죽|끊기|끊어지|빠지|나가|떨어지)으?면"
                      # Which switch port it is cabled to stays with the neighbour table and the topology chart.
                      r"|어느\s*스위치|스위치\s*포트|상단\s*스위치|꽂|(?<![a-z])(?:lldp|cdp|tor|eos)(?![a-z])|모델|토폴로지"
                      r"|topology|구성도|그려|그림"
                      r"|알림|알람|경보|(?<![a-z])(?:alerts?|alarms?)(?![a-z])|이벤트|events?"
                      r"|그래프|차트|" + _TREND_SAID + r"|(?<![a-z])(?:charts?|graphs?)(?![a-z])"
                      r"|사용률|사용량|대역폭|트래픽|처리량|(?<![a-z])(?:usage|throughput|traffic|bandwidth)(?![a-z])"
                      r"|nsx|(?<![a-z])edge(?![a-z])|엣지|(?<![a-z])vmk\d*(?![a-z])|포트\s*그룹|port\s*groups?"
                      # LACP/LAG state is not read here; a version or a build asked beside it is another answer's.
                      r"|(?<![a-z])(?:lacp|lags?)(?![a-z])|포트\s*채널|port[\s-]*channel|etherchannel"
                      r"|펌웨어|firmware|버전|빌드|(?<![a-z])(?:version|build)(?![a-z])|호환"
                      # How to, why and which command, in the words the list above did not have ("causes", "명령어",
                      # "troubleshooting"), and where a count is looked up or what its threshold is: the documents'
                      # (Q775r5-1). Not the documents' whole how-to list (kb._ASKS_HOW): 순서 · 단계 · 주의 · 사례 are in
                      # it, and "vmnic 오류 많은 순서로 보여줘" fell back to the neighbour table (Q775r5-2).
                      r"|트러블|troubleshoot|워크어라운드|workaround|매뉴얼|하는\s*법"
                      r"|(?<![a-z])(?:steps|procedure|manual|causes|caused|reasons?|commands?|esxcli|esxtop)(?![a-z])"
                      r"|best\s*-?\s*practice|베스트\s*프랙티스|recommend|documentation|(?<![a-z])docs?(?![a-z])"
                      r"|주의\s*(?:사항|점)|권장\s*(?:사항|구성|설정|값|조치)|권고|모범\s*사례|요구\s*사항|제한\s*사항"
                      r"|릴리스|(?<![a-z])release(?![a-z])|노트|명령|커맨드"
                      r"|어디\s*에?서\s*(?:봐|보[가-힣]|확인)|기준|임계|(?<![a-z])thresholds?(?![a-z])|정상\s*범위|통계\s*수준"
                      r"|보존\s*기간|언제\s*생[기겨]"
                      # What is known of it, how a count is read or cleared, from how many it is a problem: asked of the
                      # product, and the table answered them since round 4 (Q775r6-2).
                      r"|known\s+issues?|알려진\s*(?:문제|이슈)|해석|리셋|(?<![a-z])reset(?![a-z])|초기화|클리어|판단|종류"
                      r"|몇\s*건\s*(?:부터|이면|이\s*정상)|는\s*법", re.I)
# A management controller's NIC is never a vmnic; a vCenter or SDDC Manager appliance's is not either, unless the
# sentence names the host side as well ("vCenter 의 호스트 물리 NIC 상태") (Q775-4).
_NIC_OUT_OF_BAND = re.compile(r"(?<![a-z])(?:xcc|bmc|ilo|idrac|ipmi|imm|ilom)(?![a-z])", re.I)
# "vCenter 에서 NIC 다운된 거 있어?" names where it is asked, not whose NIC: only the appliance's own words are.
_NIC_APPLIANCE = re.compile(r"vcsa|어플라이언스|appliance|sddc\s*(?:manager|매니저)"
                            # "vCenter 서버" is the appliance itself, unless it is where the hosts are asked of.
                            r"|v\s*center\s*(?:서버|server)(?!\s*(?:에서|의\s*호스트))", re.I)
# A gateway's uplink is NSX's (an Edge interface, BGP), not an ESXi vmnic (Q775-2) -- unless the sentence says vmnic or
# physical NIC itself: "esx10 TEP 용 vmnic 링크 상태" is this table's, TEP traffic runs over the host's vmnics (Q775r2-2).
_NIC_GATEWAY = re.compile(r"(?<![a-z0-9])t[01](?![a-z0-9])|tier[\s-]*[01]|티어\s*[01]|(?<![a-z])(?:tep|bgp|ospf|bfd)(?![a-z])"
                          r"|게이트웨이|gateway|라우터|router", re.I)
# "물리 업링크" beside T0 is still the Edge's uplink in NSX's words: only a physical *NIC* said outright (Q775r3-2).
_NIC_NAMED_HARD = re.compile(r"(?<![a-z0-9])vmnic\d*(?![a-z])|(?<![a-z0-9])pnics?(?![a-z])"
                             r"|물리\s*(?:nics?|닉|랜\s*카드|어댑터|네트워크\s*(?:어댑터|카드))|physical\s+(?:nics?|network\s+adapters?)", re.I)
_NIC_HOST_SIDE = re.compile(r"물리|physical|(?<![a-z0-9])vmnic\d*(?![a-z])|(?<![a-z0-9])pnics?(?![a-z])|호스트"
                            r"|(?<![a-z])esxi?|(?<![a-z])hosts?(?![a-z])|업\s*링크|(?<![a-z])uplinks?(?![a-z])", re.I)


def says_physical(request: str) -> bool:
    """Whether the NIC is said to be a host's own ("물리 NIC", "vmnic2", "업링크"): a bare "NIC" is a VM's word too."""
    return bool(_NIC_PHYSICAL.search(request or ""))


def asks(request: str) -> bool:
    """"vmnic 다운된 것 있어?", "물리 NIC 링크 상태", "esx08 업링크 상태", "NIC 에러 카운터 보여줘",
    "호스트 NIC 패킷 드롭 있어?", "esx08 vmnic2 rx errors"."""
    from .kb import without_state_ask          # "상태 어떻게 돼 있어?" asks the state, not a how-to
    text = without_state_ask(request or "")
    if not _NIC_WORD.search(text) or _NIC_NOT.search(text):
        return False
    if _NIC_OUT_OF_BAND.search(text) or (_NIC_APPLIANCE.search(text) and not _NIC_HOST_SIDE.search(text)):
        return False
    if _NIC_GATEWAY.search(text) and not _NIC_NAMED_HARD.search(text):
        return False
    if _NIC_VIRTUAL.search(text) and not _NIC_PHYSICAL.search(text):
        return False
    return bool(_NIC_LINK_ASKED.search(text) or _NIC_COUNT_ASKED.search(text))



# --------------------------------------------------------------- which counts a drop sentence asks for
# The only times drop_window takes (admin decision (가) after review R786r2, 2026-11-22). Its first two versions named the
# times that keep main's route -- "새벽", "두 시간", "1시간 반", a date, "야간" -- and every list missed some: "1시간 넘게",
# "요즘", "패치 이후", "for two days" were answered with the last hour, and "오늘 오전", "어제 야간", "어젯밤 2시~3시",
# "since yesterday" went to Operations, which read another span and called it "요청한 기간" (R786r2-1·2). Now a sentence
# moves only when every time in it is one of these, and every other word is one drop_window knows (_DROP_WORDS): a word
# this list does not have is main's, which is never worse than main.
#   "now"    the last hour, the real-time samples' span: 최근/지난 N분 (N <= 60), 최근/지난 1시간, 최근/지난 한 시간, 방금,
#            지금, 현재, last N minutes (N <= 60), last 1 hour, last/past hour, right now, now;
#   "longer" one period Operations also reads (the gateway compares the minutes, backends.ops_drop_period_minutes):
#            최근/지난 N시간 (N > 1), 최근/지난 N일, 최근/지난 N주, 어제, 지난주, 최근 일주일, last N hours/days/weeks
#            (N > 1 for hours), yesterday, last week, past 24 hours.
# Not taken (review R786r3, admin decision 2026-11-22): "지난 N…" with a particle of a point in time on it ("지난 20일에",
# "지난 3일의", "지난 2주에는") -- "지난 20일에 있었어?" is the 20th just past, and Operations summed twenty days under
# "요청한 기간"; "20일에" alone was already a date (R786r2-5). The other units take the same rule though no date hides in
# them: one shape reads one way, and what is left is main's route, never worse. "최근 N…에" has no date reading and stays
# taken, and so does "지난 N일 동안에". English has no such form ("on the 20th" is no phrase here). "hr"/"hrs" is taken for
# the last hour only: Operations' time reader does not know it and fell back to its 24 hours, so a longer period said so
# moved nowhere (the minutes differ) but became a chip Operations answered with another span (R786r3-3).
# This module's own pattern, not _PERIOD: #787 renames _PERIOD's groups, and code that read them by number broke on the
# merge (R786r2-3).
_TIME_PHRASES = re.compile(
    r"(?P<ko>(?P<ko_when>최근|지난)\s*(?P<n>\d+)\s*(?P<u>분|시간|일|주)(?P<ko_for>\s*(?:동안|간|이내))?)"
    r"|(?P<hour>(?P<hour_when>최근|지난)\s*한\s*시간(?P<hour_for>\s*(?:동안|간|이내))?)"
    r"|(?P<week>최근\s*일주일(?:\s*(?:동안|간))?)"
    r"|(?P<lastweek>지난\s*주)"
    r"|(?P<yesterday>어제)"
    r"|(?P<point>방금|지금|현재)"
    r"|(?<![a-z])(?:in\s+the\s+)?(?P<en>(?P<en_when>last|past)\s+(?P<en_n>\d+)\s*(?P<en_u>minutes?|mins?|hours?|hrs?|days?|weeks?))(?![a-z])"
    r"|(?<![a-z])(?:in\s+the\s+)?(?P<en_hour>(?:last|past)\s+hour)(?![a-z])"
    r"|(?<![a-z])(?P<en_word>yesterday|last\s+week)(?![a-z])"
    r"|(?<![a-z])(?P<en_now>(?:right\s+)?now)(?![a-z])", re.I)
_KO_UNIT = {"분": 1, "시간": 60, "일": 1440, "주": 10080}
# A particle of a point in time right after the phrase ("에", "에는", "에도", "에서", "의"); not the start of a word ("에러").
_POINT_PARTICLE = re.compile(r"\s*(?:에서|에|의)(?:는|도|만)?(?![가-힣])")


def _said_as_a_point(m: "re.Match[str]") -> bool:
    """Whether a "지난 N…" phrase is a when, not a length: a particle of a point in time follows it (R786r3-1)."""
    if m.group("ko"):
        when, tail = m.group("ko_when"), m.group("ko_for")
    elif m.group("hour"):
        when, tail = m.group("hour_when"), m.group("hour_for")
    else:
        return False
    return when == "지난" and not tail and bool(_POINT_PARTICLE.match(m.string, m.end()))


def _en_unit(unit: str) -> int:
    unit = unit.lower()
    return 1 if unit.startswith("min") else 60 if unit.startswith(("hour", "hr")) else 1440 if unit.startswith("day") else 10080


def _time_of(m: "re.Match[str]") -> Optional[Tuple[str, int, str]]:
    """("now" | "longer", minutes, the words as said) for one phrase _TIME_PHRASES found; None for one it does not take
    ("최근 90분", "최근 0일", "past 7 days") -- left in the sentence, where its number is a word drop_window does not know."""
    said = re.sub(r"\s+", " ", m.group(0).strip())
    if _said_as_a_point(m):
        return None
    if m.group("ko"):
        n, per = int(m.group("n")), _KO_UNIT[m.group("u")]
        if per == 1:
            return ("now", n, said) if 1 <= n <= 60 else None
        if per == 60 and n == 1:
            return "now", 60, said
        return ("longer", n * per, said) if n >= 1 else None
    if m.group("hour") or m.group("en_hour"):
        return "now", 60, said
    if m.group("week") or m.group("lastweek"):
        return "longer", 10080, said
    if m.group("yesterday"):
        return "longer", 1440, said
    if m.group("point") or m.group("en_now"):
        return "now", 0, said
    if m.group("en_word"):
        return "longer", 1440 if m.group("en_word").lower() == "yesterday" else 10080, said
    n, per, last = int(m.group("en_n")), _en_unit(m.group("en_u")), m.group("en_when").lower() == "last"
    if per == 1:
        return ("now", n, said) if last and 1 <= n <= 60 else None
    if per == 60:
        if n == 1:
            return ("now", 60, said) if last else None
        if m.group("en_u").lower().startswith("hr"):
            return None             # Operations does not read "hrs" (R786r3-3, see above)
        return ("longer", n * 60, said) if last or n == 24 else None
    return ("longer", n * per, said) if last and n >= 1 else None


def _read_times(text: str) -> Tuple[List[Tuple[str, int, str]], str]:
    """The times drop_window takes in `text`, and the text with them blanked out (the ones it does not take stay)."""
    taken: List[Tuple[str, int, str]] = []

    def take(m: "re.Match[str]") -> str:
        got = _time_of(m)
        if got is None:
            return m.group(0)
        taken.append(got)
        return " "
    return taken, _TIME_PHRASES.sub(take, text or "")


def _times(request: str) -> List[Tuple[str, int, str]]:
    return _read_times(request)[0]


@functools.lru_cache(maxsize=1)
def _drop_words() -> "re.Pattern[str]":
    """The words other than a name and a time a drop sentence may hold and still move: what the table reads and counts
    (_DROP_THINGS) and the ways of asking for it, in the endings vim_client.said writes. No time word and nothing of how
    often or since when ("요즘", "자주", "이후", "since") -- vim_client's _SWEEP_ASKED_WITH has those, and _OWNED has the
    period words asked_period reads ("한", "주", and in #787 "두", "시간"), so neither is used here. Built on first use:
    vim_client imports this module."""
    from .vim_client import _END_IS, said
    nouns = (r"물리|업링크|랜카드|랜|카드|닉|네트워크|어댑터|호스트|링크|패킷|수신|송신|에러|오류|드롭|드랍|유실|손실|폐기|카운터"
             r"|통계|건수|값|수|상태|현황")
    asked = "|".join((
        said("있어", "있었", "있", "있는"), said("없어", "없었", "없", "없는"), said("많아", "많았", "많", "많은", "많이"),
        said("괜찮아", "괜찮았", "괜찮", "괜찮은"), said("발생해", "발생했", "발생하", "발생한", "발생합니까"),
        rf"(?:상태|정상|문제|장애|이상|발생){_END_IS}?", "(?:이상|문제)(?:" + said("없어", "없었", "없", "없는") + ")",
        r"현황|어때|어때요|어떤가|어떤가요|어떤지|어떻습니까",
        r"(?:보여|알려|확인해|점검해|체크해|봐)(?:줘|줘요|주세요|줄래|줄래요|주실래요|주십시오|주시겠어요|주시죠)",
        r"보여|확인|확인해|확인해요|점검|점검해|체크|체크해|줘|줘요|주세요|부탁|부탁해|부탁해요|부탁드려요|부탁드립니다|부탁합니다",
        r"우리|저희|이|그|저|운영|클러스터|서버|장비|환경|인프라|혹시|좀|다|전부|전체|모든|모두|각|가장|제일|어느|어떤|몇|개|별|마다"
        r"|순서대로|순으로|순",
        rf"(?:것|거|게|건)(?:{_END_IS})?",
        r"is|are|was|were|the|a|an|of|on|in|at|for|to|by|per|with|and|or|any|all|each|show|list|check|see|get|give|tell|me"
        r"|there|my|our|do|does|did|have|has|had|it|that|what|please|seen|happening|occurring|occurred"))
    return re.compile(rf"(?:{nouns})+|{_DROP_THINGS}|{asked}", re.I)


# What the table reads and counts, in the words _OWNED has for them (test_pnic_health checks each is one _OWNED knows):
# its own list, for _OWNED holds period words too. "누적" is not here -- a count since boot is neither the hour nor a
# period (_TOTAL_SAID).
_DROP_THINGS = (
    r"p?nics?|vmnic|물리|physical|업링크|uplinks?|랜카드|랜|카드|닉|네트워크|network|어댑터|adapters?|cards?|호스트|hosts?|esxi?"
    r"|링크|link|패킷|packets?|rx|tx|수신|송신|이중화|반이중|듀플렉스|duplex"
    r"|down|status|state|health|healthy|failed"
    r"|에러|오류|errors?|crc|fcs|드롭|드랍|drops?|dropped|유실|손실|폐기|discards?|카운터|counters?|overruns?"
    r"|통계|stats?|statistics|건수|건|값")


def _says_only_drops(text: str) -> bool:
    """Whether `text` (a sentence with its taken times blanked out) holds nothing but names and _drop_words(): a number
    left is a time or a count drop_window does not read ("20일에", "2h30m", "1.5시간", "2시~3시"); any other word, one it
    does not know ("요즘", "이후", "오전", "since", "vs") -- main's route."""
    from .vim_client import _SWEEP_NAME, _SWEEP_PARTICLE, _SWEEP_WORD
    known = _drop_words()
    for word in _SWEEP_WORD.findall(" ".join((text or "").lower().split())):
        if word[0].isdigit():
            return False
        if word[0].isascii():
            if not (_SWEEP_NAME.fullmatch(word) or known.fullmatch(word)):
                return False
            continue
        stem = _SWEEP_PARTICLE.sub("", word)
        if stem and not (known.fullmatch(word) or known.fullmatch(stem)):
            return False
    return True


def _drop_times(request: str) -> Optional[List[Tuple[str, int, str]]]:
    """The times of a sentence drop_window may move, or None: one with a word it does not know (_says_only_drops)."""
    from .kb import without_state_ask          # "상태 어떻게 돼 있어?" asks the state, as asks() reads it
    taken, rest = _read_times(without_state_ask(request or ""))
    return taken if _says_only_drops(rest) else None


def _the_longer_period(request: str) -> Optional[Tuple[str, int, str]]:
    """The one longer period the sentence says and nothing else of time -- None for none, two, or one beside "지금"."""
    taken = _drop_times(request) or []
    return taken[0] if len(taken) == 1 and taken[0][0] == "longer" else None


def asked_minutes(request: str) -> int:
    """How many minutes drop_window's "longer" period is ("최근 7일" -> 10080, "어제" -> 1440, "지난주" -> 10080); 0 for
    none. The gateway sends the sentence on only when Operations reads the same number of minutes (R786-2)."""
    got = _the_longer_period(request)
    return got[1] if got else 0


def longer_period(request: str) -> str:
    """drop_window's "longer" period in the sentence's own words ("최근 7일", "어제"), "" for none: a chip asks it as said,
    never as a length read here (R786r2-5)."""
    got = _the_longer_period(request)
    return got[2] if got else ""


def drop_window(request: str) -> str:
    """Which counts a host's physical NIC sentence asks for: "now", "longer" or "" (neither: main's route).

    The admin's decision (2026-11-21 20:30, #768 G-62): a physical NIC's drops with no period or one of an hour at most
    are this table's -- the host's real-time samples, about the last hour, per vmnic. A longer period is Operations'
    drop counters (net|droppedRx/Tx_summation, kept for weeks). Before it the same question split on its words:
    "esx10 NIC 패킷 드롭" went to Operations' 24 hours, "esx10 vmnic 드롭" to this table.

    Only what is sure moves (admin decision (가), 2026-11-22, after review R786r2): every word of the sentence is a name,
    a word of _drop_words() or one of the times _TIME_PHRASES takes. "now" is no time at all or only the last hour's;
    "longer" is exactly one longer period and nothing else of time -- the gateway sends it on only when Operations reads
    it as the same number of minutes (R786-1·2). Anything else is "": a trend ("늘고", "추이"), a comparison ("어제 대비",
    "yesterday vs today", R786r2-6), a part of the day, a date, "since …", "N시간 넘게", "이틀" -- words this reader does
    not know, so main's route answers, as it did.

    "" too for a sentence with a VM word anywhere (#418: "sc-fill01 VM 에서 패킷드롭이 있는지" is the VM's counters in
    Operations; a VM's uplink is still the VM's -- adding the NIC words alone made four VM sentences worse, Q775-3), for
    one with no sign of the host side (a bare "NIC 드롭 있어?" may be a VM's NIC), for what the table does not answer
    (asks()); a count since boot ("누적", "since boot") is a word _drop_words() does not have. A longer period with one
    vmnic named is "" as well: Operations reads a host's drops summed over its NICs, never one vmnic's, so that question
    keeps the table and its "not in these values" line, and so is one with the NICs asked one by one ("vmnic 별",
    "NIC마다", R786r3-2). "지난 N일에" -- with a particle of a point in time -- is a date, not a period (R786r3-1).
    """
    text = request or ""
    if _NIC_VIRTUAL.search(text) or not _NIC_HOST_SIDE.search(text) or not asks(text):
        return ""
    taken = _drop_times(text)
    if taken is None:
        return ""
    if all(kind == "now" for kind, _, _ in taken):
        return "now"
    if len(taken) != 1:
        return ""
    return "" if _ONE_NIC.search(text) or _PER_NIC.search(text) else "longer"


# The NICs asked one by one ("vmnic 별", "NIC마다", "업링크 별로", "각 vmnic", "per nic"): Operations has the host's sum
# only, so over a longer period that question is the table's, as one vmnic named is (R786r3-2). "수신 송신 별" is not
# here -- Operations reads rx and tx apart.
_NIC_ONE_BY_ONE = (r"(?:(?<![a-z])(?:vm|p)?nics?\d*(?![a-z])|닉|업\s*링크|(?<![a-z])uplinks?(?![a-z])|랜\s*카드|카드|어댑터"
                   r"|(?<![a-z])(?:adapters?|cards?)(?![a-z]))")
_PER_NIC = re.compile(rf"{_NIC_ONE_BY_ONE}\s*(?:별로|별|마다|각각)"
                      rf"|(?:(?<![가-힣])각|(?<![a-z])(?:per|each|every|by))\s*(?:물리\s*|physical\s+)?{_NIC_ONE_BY_ONE}", re.I)
