"""ESXi host information with the numbers an operator looks at first.

"ESX 호스트 정보", "호스트 상세 정보 보여줘", "esx08.rainbow.lab 상세 정보 보여줘"
came back on 159 (2026-10-21) as the REST host list: name, connection
state, power state, host id. The REST host record has nothing else, so the
admin asked for the useful defaults -- CPU and memory usage, resident VMs,
server model, physical cores and hyper-threading -- from the vSphere SDK.

One PropertyCollector call reads hosts, VMs (power state only) and
clusters (name only) together, so the answer costs one round trip however
many hosts there are. When the SDK path is off or the read fails, the
caller falls back to the REST list and says which columns could not be
read; a missing number is never shown as 0.

ESXi 호스트 정보: 사용률·VM 수·모델·코어·HT 를 기본으로. SDK 한 번 읽기.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import host_connection

Row = Dict[str, Any]

HOST_PROPS = ["name", "parent", "vm", "runtime.connectionState", "runtime.powerState",
              "runtime.inMaintenanceMode", "summary.quickStats", "summary.hardware",
              "summary.config.product", "config.hyperThread", "config.graphicsInfo"]
# config.template: a template is registered on a host but is not a VM that
# runs there (QA L4).
VM_PROPS = ["runtime.powerState", "config.template"]
CLUSTER_PROPS = ["name"]

# The columns of the list, in the order the admin asked for them. Folding
# drops them from the end of FOLD_ORDER first, rows only after that.
COLUMNS = ["호스트", "클러스터", "상태", "CPU%", "메모리%", "VM(켜짐/전체)", "모델",
           "소켓·코어·스레드", "HT", "ESXi"]
FOLD_ORDER = ["ESXi", "클러스터", "소켓·코어·스레드", "모델", "HT", "상태"]
# Columns that may be lifted into one "공통" line when every host has the
# same value -- nothing is lost, so this is tried before any column is cut.
LIFTABLE = ["클러스터", "상태", "모델", "소켓·코어·스레드", "HT", "ESXi"]

SDK_GAP = ("CPU·메모리 사용률, VM 수, 모델, 코어, 하이퍼스레딩은 vSphere SDK 경로를 쓸 수 없어 "
           "읽지 못했습니다(표에 없는 값은 0 이 아니라 '읽지 못함' 입니다).")


# --------------------------------------------------------------- routing
_SUBJECT = re.compile(r"호스트|(?<![a-z])(?:hosts?|esxi?)(?![a-z])", re.I)
_INFO = re.compile(r"정보|상세|목록|리스트|스펙|사양|현황|(?<![a-z])(?:info|details?|list|specs?|overview)(?![a-z])",
                   re.I)
# Narrower host questions keep their own routes: version, power/maintenance
# state, hardware and GPU, network and physical wiring, charts, metrics
# (Operations), documents, VM-per-host counts and cluster breakdowns.
_NARROWER = re.compile(
    r"버전|version|빌드|build|꺼져|꺼진|켜져|켜진|전원|power|대기|standby|유지\s*보수|maintenance|점검|상태"
    r"|gpu|그래픽|드라이버|driver|vib|하드웨어|hardware|시리얼|serial|bios|바이오스|제조사|vendor|펌웨어|firmware"
    r"|vmk|vmkernel|mtu|업링크|uplink|vmnic|nic|lldp|cdp|스위치|switch|네트워크|network|포트|물리|physical"
    r"|구성도|토폴로지|topology|관계|그려|그림|다이어그램|diagram"
    r"|사용률|사용량|추이|성능|performance|지표|metric|top\s*\d|상위|하위|가장|높은|낮은"
    r"|알람|alarm|경고|로그|(?<![a-z])logs?(?![a-z])|이벤트|event|인증서|cert"
    r"|방법|절차|(?<![a-z])how(?![a-z])|문서|(?<![a-z])kb(?![a-z])|매뉴얼|가이드|guide|vsan|데이터\s*스토어|datastore|스토리지|storage"
    r"|가상\s*머신|(?<![a-z])vms?(?![a-z])|올라간|올라가|몇\s*대|개수|count|클러스터\s*별|각\s*클러스터|비교|compare|추가|삭제|설정"
    # A filtered or sorted list keeps the REST list with its filter (QA L2).
    r"|끊긴|끊어진|끊김|disconnect|응답\s*없|not\s*responding|이름\s*순|정렬|(?<![a-z])sort|csv|엑셀|excel|순으로"
    # "ESX 9.0 에서 지원 안 되는 CPU 목록" is the product's list (KB 428874), not this environment's hosts (#394).
    r"|지원\s*(?:안\s*(?:되|돼)|되지\s*않|불가)|미지원|deprecated|호환",
    re.I)
_IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")


def _host_like(name: str) -> bool:
    """esx08, ks-mgmt-esx01.rainbow.lab, 10.0.0.11 (a host added by IP)."""
    low = (name or "").lower()
    return bool(_IPV4.fullmatch(low) or re.search(r"(?:^|[-_.])esxi?\d", low))


def host_shaped(name: str) -> bool:
    """esx08, ks-mgmt-esx01.rainbow.lab -- not an address: an IP in a
    sentence is as often a vmk port as a host added by IP, so a miss on
    one is no proof the host is absent."""
    low = (name or "").lower()
    return _host_like(low) and not _IPV4.fullmatch(low)


def target_name(request: str, name: str = "", in_sentence: str = "") -> str:
    """The host the sentence names: the call's name, the sentence's name
    token, or an IPv4 address ("10.0.0.11 호스트 정보"; the name token
    rule skips addresses)."""
    if name or in_sentence:
        return name or in_sentence
    m = _IPV4.search(request or "")
    return m.group(0) if m else ""


def asks_host_info(request: str, named: str = "") -> bool:
    """Is this the general "show me the host(s)" question?

    Args:
        request: The user's sentence.
        named: The one object name the sentence (or the call) carries.

    Returns:
        True for "ESXi 호스트 정보", "호스트 상세 정보", "esx08 사양" and the
        like; False when a narrower host question owns the sentence, or the
        name is not a host's ("bvx-testvm01 호스트 정보" is about a VM).
    """
    text = request or ""
    if not _INFO.search(text) or _NARROWER.search(text):
        return False
    if host_connection.asked(text) in host_connection.SAID:
        return False                     # "연결되지 않은 호스트 목록": the REST list, with its filter, as "연결 끊긴 …" already was
    if named:
        return _host_like(named) or ("." in named and bool(_SUBJECT.search(text))
                                     and not re.match(r"[a-z]+-", named.lower()))
    return bool(_SUBJECT.search(text))


def may_name_a_host(request: str, named: str = "") -> bool:
    """The host-information question that carries a name with no host's shape ("ks-host-07 호스트 정보").

    asks_host_info reads a host off the name's shape (esx08, a dotted name not "word-..."), so a customer's own host name
    ("ks-host-07", "node-a1") got the REST name route's "no match" beside a host the inventory has (#748 review R748b-1,
    admin decision 11-19: pick the host from the inventory). Whether the name is a host is the inventory's to say
    (pick); this only says the sentence is the question and the name has no such shape. The sentence must say host
    ("호스트", "esx"): "db-01 정보" is a VM's question, and a read of every host for each of those is not worth it.

    Args:
        request: The user's sentence.
        named: The one object name the sentence (or the call) carries.

    Returns:
        True when asks_host_info is False only because of the name's shape.
    """
    low = (named or "").strip().lower()
    if not low or _host_like(low) or _IPV4.search(low):
        return False
    # The words of the sentence without the name's own: "ks-host-07 정보" has "host" in the name, and "log-host-1" has
    # "log" -- neither is the sentence saying host or asking something narrower.
    short = low.split(".")[0]
    text = " ".join(t for t in (request or "").split()
                    if low not in t.lower() and t.lower().strip("?,.!").split(".")[0] != short)
    if not _INFO.search(text) or _NARROWER.search(text):
        return False
    return bool(_SUBJECT.search(text))


# --------------------------------------------------------------- collect
def collect_blocking(si, vim) -> Dict[str, Any]:
    """Hosts, VM power states and cluster names in ONE RetrievePropertiesEx.

    Blocking; run it in a worker thread.

    Returns:
        {"hosts": [row per host: the HOST_PROPS paths + "_moid"],
         "vm_power": {vm moid: power state},
         "clusters": {cluster moid: name}}
    """
    content = si.RetrieveContent()
    kinds = [vim.HostSystem, vim.VirtualMachine, vim.ClusterComputeResource]
    view = content.viewManager.CreateContainerView(content.rootFolder, kinds, True)
    try:
        traversal = vim.PropertyCollector.TraversalSpec(
            name="toView", path="view", skip=False, type=vim.view.ContainerView)
        obj_spec = vim.PropertyCollector.ObjectSpec(obj=view, skip=True, selectSet=[traversal])
        prop_specs = [vim.PropertyCollector.PropertySpec(type=vim.HostSystem, all=False, pathSet=HOST_PROPS),
                      vim.PropertyCollector.PropertySpec(type=vim.VirtualMachine, all=False, pathSet=VM_PROPS),
                      vim.PropertyCollector.PropertySpec(type=vim.ClusterComputeResource, all=False,
                                                         pathSet=CLUSTER_PROPS)]
        filter_spec = vim.PropertyCollector.FilterSpec(objectSet=[obj_spec], propSet=prop_specs)
        out: Dict[str, Any] = {"hosts": [], "vm_power": {}, "clusters": {}}
        result = content.propertyCollector.RetrievePropertiesEx(
            specSet=[filter_spec], options=vim.PropertyCollector.RetrieveOptions())
        while result is not None:
            for obj in result.objects:
                props = {p.name: p.val for p in (obj.propSet or [])}
                moid = obj.obj._moId
                if isinstance(obj.obj, vim.HostSystem):
                    props["_moid"] = moid
                    props["_unread"] = [str(getattr(m, "path", "")) for m in getattr(obj, "missingSet", None) or []]
                    out["hosts"].append(props)
                elif isinstance(obj.obj, vim.VirtualMachine):
                    out["vm_power"][moid] = str(props.get("runtime.powerState") or "")
                    if props.get("config.template"):
                        out.setdefault("vm_template", []).append(moid)
                else:
                    out["clusters"][moid] = str(props.get("name") or "")
            token = getattr(result, "token", None)
            if not token:
                break
            result = content.propertyCollector.ContinueRetrievePropertiesEx(token=token)
        return out
    finally:
        try:
            view.Destroy()
        except Exception:                       # noqa: BLE001
            pass


# --------------------------------------------------------------- shape
def _get(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        obj = obj.get(part) if isinstance(obj, dict) else getattr(obj, part, None)
    return obj


def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _state(row: Row) -> str:
    conn = str(row.get("runtime.connectionState") or "").lower()
    power = str(row.get("runtime.powerState") or "").lower()
    if conn == "disconnected":
        return "연결 끊김"
    if conn == "notresponding":
        return "응답 없음"
    if row.get("runtime.inMaintenanceMode"):
        return "유지보수 모드"
    if power == "standby":
        return "대기"
    if power == "poweredoff":
        return "꺼짐"
    return "연결됨" if conn == "connected" else (conn or "—")


def _ht(info: Any) -> str:
    if info is None:
        return "—"
    available = _get(info, "available")
    if available is False:
        return "지원 안 함"
    if _get(info, "active"):
        return "사용"
    if _get(info, "config"):
        # Turned on in the config but not active until the host reboots.
        return "미사용(재부팅 후 사용)"
    return "미사용" if available else "—"


def _gpu(graphics: Any) -> str:
    """The physical GPUs, counted the way the hardware sweep counts them --
    its shaping is reused so the two answers can never disagree."""
    if not graphics:
        return ""
    try:
        from .vim_client import _hardware_rows
        return _hardware_rows([{"name": "", "config.graphicsInfo": graphics}])[0].get("gpus", "")
    except Exception:                           # noqa: BLE001
        return ""


def shape(raw: Dict[str, Any]) -> List[Row]:
    """One plain row per host (numbers stay None when the host did not report them)."""
    power = raw.get("vm_power") or {}
    clusters = raw.get("clusters") or {}
    rows: List[Row] = []
    for h in raw.get("hosts") or []:
        hw = h.get("summary.hardware")
        stats = h.get("summary.quickStats")
        mhz, cores = _num(_get(hw, "cpuMhz")), _num(_get(hw, "numCpuCores"))
        mem_bytes = _num(_get(hw, "memorySize"))
        cpu_used, mem_used = _num(_get(stats, "overallCpuUsage")), _num(_get(stats, "overallMemoryUsage"))
        # A disconnected host keeps its last quickStats at 0, and so does one
        # in standby (DPM) or powered off while still connected: that is "not
        # reported", not "idle" (QA M5).
        reporting = (str(h.get("runtime.connectionState") or "").lower() == "connected"
                     and str(h.get("runtime.powerState") or "poweredOn").lower() == "poweredon")
        cpu_pct = (cpu_used / (mhz * cores) * 100) if (reporting and cpu_used is not None and mhz and cores) else None
        mem_mb = mem_bytes / 1024 / 1024 if mem_bytes else None
        mem_pct = (mem_used / mem_mb * 100) if (reporting and mem_used is not None and mem_mb) else None
        templates = set(raw.get("vm_template") or [])
        vm_refs = [ref for ref in (h.get("vm") or []) if getattr(ref, "_moId", None) not in templates]
        states = [power.get(getattr(ref, "_moId", None) or "", "") for ref in vm_refs]
        listed = "vm" not in (h.get("_unread") or ())
        parent = h.get("parent")
        product = h.get("summary.config.product")
        version, build = str(_get(product, "version") or ""), str(_get(product, "build") or "")
        rows.append({
            "host": str(h.get("name") or ""),
            "cluster": clusters.get(getattr(parent, "_moId", None) or "", ""),
            "state": _state(h),
            "cpu_pct": cpu_pct, "mem_pct": mem_pct,
            "cpu_used_ghz": cpu_used / 1000 if cpu_pct is not None else None,
            "cpu_total_ghz": (mhz * cores) / 1000 if (mhz and cores) else None,
            "mem_used_gib": mem_used / 1024 if mem_pct is not None else None,
            "mem_gib": mem_bytes / 1024 ** 3 if mem_bytes else None,
            # A list the collector says it could not read is not an empty one (one it only leaves out is: a host with no VM may come so), and a VM whose power was not read is not one that is off.
            "vms": len(vm_refs) if listed else None,
            "vms_on": sum(1 for s in states if s.lower() == "poweredon") if listed and all(states) else None,
            "vendor": str(_get(hw, "vendor") or "").strip(),
            "model": str(_get(hw, "model") or "").strip(),
            "cpu_model": re.sub(r"\s+", " ", str(_get(hw, "cpuModel") or "")).strip(),
            "sockets": _get(hw, "numCpuPkgs"), "cores": _get(hw, "numCpuCores"),
            "threads": _get(hw, "numCpuThreads"),
            "ht": _ht(h.get("config.hyperThread")),
            "esxi": (f"{version} ({build})" if version and build else version or
                     str(_get(product, "fullName") or "")),
            "gpu": _gpu(h.get("config.graphicsInfo")),
        })
    rows.sort(key=lambda r: r["host"].lower())
    return rows


# --------------------------------------------------------------- render
def _pct(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return "<1%" if 0 < value < 1 else f"{value:.0f}%"


def _short(host: str) -> str:
    return host.split(".")[0] if re.match(r"esxi?\d", host.lower()) else host


def _model(r: Row) -> str:
    return f"{r['vendor']} {r['model']}".strip() or "—"


def _topology(r: Row) -> str:
    parts = [r.get("sockets"), r.get("cores"), r.get("threads")]
    return "·".join(str(p) if p not in (None, "") else "?" for p in parts) if any(
        p not in (None, "") for p in parts) else "—"


def _vms_said(r: Row, gap: str = "") -> str:
    if r["vms"] is None:
        return "읽지 못함" if gap else "수는 읽지 못함"
    return f"{r['vms']}대{gap}(켜짐 {'읽지 못함' if r['vms_on'] is None else r['vms_on']})"


def _cell(text: Any) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def _cells(r: Row) -> Dict[str, str]:
    return {"호스트": r["host"], "클러스터": r["cluster"] or "(단독)", "상태": r["state"],
            "CPU%": _pct(r["cpu_pct"]), "메모리%": _pct(r["mem_pct"]),
            "VM(켜짐/전체)": "/".join("—" if n is None else str(n) for n in (r["vms_on"], r["vms"])), "모델": _model(r),
            "소켓·코어·스레드": _topology(r), "HT": r["ht"], "ESXi": r["esxi"] or "—"}


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def headline(rows: Sequence[Row], named: bool = False) -> str:
    if not rows:
        return "호스트가 없습니다."
    if named and len(rows) == 1:
        r = rows[0]
        line = (f"{r['host']}: {_model(r)} — CPU {_pct(r['cpu_pct'])}, 메모리 {_pct(r['mem_pct'])}, "
                f"VM {_vms_said(r)}")
        if r["cpu_pct"] is None or r["mem_pct"] is None:
            line += f" · 사용률은 호스트가 보고하지 않았습니다({r['state']})"
        return line + "."
    with_stats = [r for r in rows if r["cpu_pct"] is not None and r["mem_pct"] is not None]
    read = [r for r in rows if r["vms"] is not None]
    total = {"vms": sum(r["vms"] for r in read) if read or not rows else None, "vms_on": sum(r["vms_on"] or 0 for r in read) if all(r["vms_on"] is not None for r in read) else None}
    vms = _vms_said(total) + (f", VM 목록을 읽지 못한 호스트 {len(rows) - len(read)}대는 뺌" if read and len(read) < len(rows) else "")
    line = f"호스트 {len(rows)}대"
    if with_stats:
        cpu = sum(r["cpu_pct"] for r in with_stats) / len(with_stats)
        mem = sum(r["mem_pct"] for r in with_stats) / len(with_stats)
        line += f" — CPU 평균 {_pct(cpu)}, 메모리 평균 {_pct(mem)}, VM {vms}."
        top_cpu = max(with_stats, key=lambda r: r["cpu_pct"])
        top_mem = max(with_stats, key=lambda r: r["mem_pct"])
        if len(with_stats) > 1:
            line += (f" CPU 최고 {_short(top_cpu['host'])} {_pct(top_cpu['cpu_pct'])},"
                     f" 메모리 최고 {_short(top_mem['host'])} {_pct(top_mem['mem_pct'])}.")
        missing = len(rows) - len(with_stats)
        if missing:
            line += f" 사용률을 보고하지 않은 호스트 {missing}대는 평균에서 뺐습니다."
    else:
        line += f" — VM {vms}. 사용률을 보고한 호스트가 없습니다."
    return line


def single_table(r: Row) -> str:
    cpu = _pct(r["cpu_pct"])
    if r["cpu_pct"] is not None and r["cpu_total_ghz"]:
        cpu += f" ({r['cpu_used_ghz']:.1f} / {r['cpu_total_ghz']:.1f} GHz)"
    mem = _pct(r["mem_pct"])
    if r["mem_pct"] is not None and r["mem_gib"]:
        mem += f" ({r['mem_used_gib']:.0f} / {r['mem_gib']:.0f} GiB)"
    items = [("클러스터", r["cluster"] or "(단독)"), ("상태", r["state"]),
             ("CPU 사용률", cpu), ("메모리 사용률", mem),
             ("VM", _vms_said(r, " ")), ("모델", _model(r)),
             ("CPU", r["cpu_model"] or "—"),
             ("소켓·코어·스레드", _topology(r)), ("하이퍼스레딩", r["ht"]),
             ("메모리", f"{r['mem_gib']:.0f} GiB" if r["mem_gib"] else "—"),
             ("ESXi", r["esxi"] or "—")]
    if r.get("gpu"):
        items.append(("GPU", r["gpu"]))
    return _table(["항목", "값"], items)


def _list_variants(rows: Sequence[Row]):
    """(columns, common line, rows shown, fold note) from fullest to leanest."""
    cells = [_cells(r) for r in rows]
    yield list(COLUMNS), "", len(rows), ""
    lifted = [c for c in LIFTABLE if len(rows) > 1 and len({x[c] for x in cells}) == 1]
    cols = [c for c in COLUMNS if c not in lifted]
    common = " · ".join(f"{c} {cells[0][c]}" for c in lifted)
    if lifted:
        yield cols, common, len(rows), ""
    dropped: List[str] = []
    for c in FOLD_ORDER:
        if c in cols:
            cols = [x for x in cols if x != c]
            dropped.append(c)
            yield list(cols), common, len(rows), "접은 열: " + ", ".join(dropped)
    for shown in range(len(rows) - 1, 0, -1):
        yield list(cols), common, shown, "접은 열: " + ", ".join(dropped) if dropped else ""


def answer(rows: List[Row], name: str, envelope: Row,
           fits: Callable[[Row], bool], cluster: str = "") -> Row:
    """The reply: headline + table, folded until it fits.

    Folding keeps every host as long as possible: constant columns are
    lifted into one "공통" line first (nothing lost), then columns go in
    FOLD_ORDER, and only then rows -- each step says what it left out.
    """
    out = dict(envelope)
    named = bool(name)
    line = f"{cluster} 클러스터의 " * bool(cluster) + headline(rows, named)
    out["headline"] = line
    out["data"] = []
    note = ("Output `reply` exactly as given -- the first line, the table and every line under it. "
            "Add no sentence of your own.")
    if named and len(rows) == 1:
        out["reply"] = line + "\n\n" + single_table(rows[0])
        out["note"] = note
        return out
    last = out
    for cols, common, shown, folded in _list_variants(rows):
        body = _table(cols, [[_cells(r)[c] for c in cols] for r in rows[:shown]])
        parts = [line, ""]
        if common:
            parts += [f"공통: {common}", ""]
        parts.append(body)
        tail = []
        if folded:
            tail.append(folded + " — \"<호스트> 정보\" 로 한 대씩 보면 전부 나옵니다.")
        if shown < len(rows):
            # Three names at most: the full list grew with the hosts it left
            # out and pushed 40 hosts at 1000 over the cap (QA M3).
            left = [_short(r["host"]) for r in rows[shown:]]
            rest = ", ".join(left[:3]) + (f" 외 {len(left) - 3}대" if len(left) > 3 else "")
            tail.append(f"나머지 {len(left)}대({rest})는 표에서 뺐습니다 — \"<호스트> 정보\" 로.")
        if tail:
            parts += [""] + tail
        candidate = dict(out)
        candidate["reply"] = "\n".join(parts)
        candidate["note"] = note
        if folded or shown < len(rows):
            candidate["folded"] = True             # the reply says what; not twice on the wire
        last = candidate
        if fits(candidate):
            return candidate
    # Not even one row fits: the headline still has the totals.
    candidate = dict(out)
    candidate.update({"reply": line + "\n\n표는 응답 상한 때문에 뺐습니다 — \"<호스트> 정보\" 로 한 대씩.",
                      "note": note, "folded": True})
    return candidate if fits(candidate) else last


def pick(rows: List[Row], name: str) -> Tuple[List[Row], str]:
    """The rows for one named host ("esx08" finds esx08.rainbow.lab), and
    the name as the inventory spells it; ([], name) when there is none."""
    want = (name or "").strip().lower()
    hit = [r for r in rows if r["host"].lower() == want
           or ("." not in want and r["host"].lower().split(".")[0] == want)]
    return hit, (hit[0]["host"] if len(hit) == 1 else name)
