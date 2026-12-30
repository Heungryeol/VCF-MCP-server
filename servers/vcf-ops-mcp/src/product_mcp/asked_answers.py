"""asked_shapes 가 읽은 물음의 답. / The answers to the questions asked_shapes reads.

값은 Operations 가 준 것만 낸다: 읽지 못한 것은 0 이나 없음이 아니라 읽지 못했다고 하고, 이 서버가 읽지 않는 값은 읽지 않는다고 한다.
Only what Operations gave: a failed read is said as one, never as zero or none, and a value this server does not read is said not to be read.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, NamedTuple, Optional

from . import asked_shapes as shapes
from . import paging, scope
from .objname import first_label

DAY = 86_400_000
_LEVELS = ("CRITICAL", "IMMEDIATE", "WARNING", "INFORMATION")
_KIND_ARGUMENT = re.compile(r"\s*(?:vms?|virtualmachines?|가상\s*머신|hosts?|hostsystem|호스트|esxi|nsx(?:-t)?|datastores?|데이터\s*스토어|clusters?|클러스터|알림|alerts?|객체|대상|전체|all"
                            r"|(?:vcf\s*)?operations|어댑터|adapters?)?\s*", re.I)


def kind_argument(name: str) -> bool:
    """이름 칸이 비었거나 종류 낱말뿐인가. / Whether `name` is empty or a kind word only."""
    return bool(_KIND_ARGUMENT.fullmatch(name or ""))


def _reply(text: str, **used) -> Dict[str, Any]:
    return {"status": "ok", "ok": True, "reply": text, "used": used}


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Optional[Dict[str, Any]]:
    """그 물음의 답, 아니면 None(전의 길). 이름 칸에 종류 낱말만 온 호출도 같은 물음이다. / None for any other sentence. A kind word in `name` asks the same."""
    if not kind_argument(name):
        return None
    if name and shapes.iops_rank(request):
        return await svc._query_routed(request=request, budget=budget)
    if shapes.disk_allocation(request):
        return allocation_elsewhere()
    if shapes.vm_count_over_time(request):
        return count_not_read()
    if shapes.adapters(request):
        return await adapters(svc, budget)
    if shapes.own_version(request):
        return await own_version(svc)
    op = svc.index.get("post_suite_api_api_alerts_query")
    if op is None:
        return None
    days = shapes.alerts_than(request)
    if days:
        return await alerts_than(svc, op, days)
    many = shapes.alerts_by_object(request)
    if many:
        return await svc._alert_summary(many.request, op, svc._detect_alert_query(many.request), budget, top=many.n)
    pick = shapes.alert_pick(request)
    if pick is None:
        return None
    if not pick.without and not pick.nsx:
        return await svc._query_routed(request=pick.request, budget=budget)
    return await svc._alert_summary(pick.request, op, svc._detect_alert_query(pick.request), budget, pick=pick)


def allocation_elsewhere() -> Dict[str, Any]:
    """할당된 디스크 크기 순위는 vCenter 의 것이다. 지표를 읽지 못해 CPU 사용률 순위였다(159 12-29).
    The disk a VM was given is vCenter's to rank; with no metric read it was a ranking by CPU usage."""
    return {"error": "not_available_yet", "topic": "vm_disk_allocation", "owner": "vCenter", "owned_by": "vCenter", "when": "",
            "redirect": "other_tool", "other_tool": "vcenter_query",
            "suggested_reply": "VM 에 할당된 디스크 크기는 vCenter 에서 읽습니다. '디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어' 로 vCenter 에 물어봐 주세요. "
                               "Operations 가 순위를 낼 수 있는 것은 사용량입니다('디스크 사용량 상위 5개 VM').",
            "next_step": "Ask vcenter_query. Do not substitute a different metric."}


def count_not_read() -> Dict[str, Any]:
    text = ("VM 개수가 기간에 따라 어떻게 변했는지는 이 서버가 읽지 않습니다(VM count over time is not read) -- VM 이 늘거나 줄지 않았다는 뜻이 아닙니다. "
            "지금 VM 수는 'VM 몇 대야?' 로, 새로 만든 VM 은 '이번 주에 새로 만든 VM 보여줘' 로 vCenter 에 물어봐 주세요.")
    return {"error": "no_match", "detail": "VM count over time is not read", "suggested_reply": text}


async def adapters(svc, budget: Optional[int]) -> Optional[Dict[str, Any]]:
    """어댑터마다 마지막 수집 시각. 응답이 상한을 넘어 빈 목록이 나갔다. API 에는 "수집 중" 이라는 값이 없어 시각으로 말한다.
    Each adapter's last collection. The list came back empty over the cap. The API has no "collecting" field, so the time is what is said."""
    op = svc.index.get("enumerateAdapterInstances") or svc.index.get("get_suite_api_api_adapters")
    if op is None:
        return None
    out = await svc.invoke_api(op.op_id, limit=0, budget=5_000_000)
    why = svc._read_failed(out)
    if why:
        return svc._list_read_failed(out, "어댑터 목록", "adapter list")
    data = out.get("data")
    items = next((v for v in data.values() if isinstance(v, list)), []) if isinstance(data, dict) else data if isinstance(data, list) else []
    items = [a for a in items if isinstance(a, dict)]
    if not items:
        return None
    now = int(time.time() * 1000)

    def key(a):
        k = a.get("resourceKey")
        return k if isinstance(k, dict) else a

    def last(a):
        v = a.get("lastCollected")
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None

    def late(a):
        v = last(a)
        every = a.get("monitoringInterval")
        return v is not None and now - v > 3 * 60_000 * (every if isinstance(every, (int, float)) and every > 0 else 5)
    old, never = [a for a in items if late(a)], [a for a in items if last(a) is None]
    items.sort(key=lambda a: (last(a) is not None, last(a) or 0))
    rows = [{"어댑터(Adapter)": str(key(a).get("name") or "-"), "종류(Kind)": str(key(a).get("adapterKindKey") or key(a).get("adapter") or "-"),
             "마지막 수집(Last collected)": svc._kst(int(last(a)))[:16] + " KST" if last(a) else "기록 없음",
             "메시지(Message)": re.sub(r"\s+", " ", str(a.get("messageFromAdapterInstance") or "-")).replace("|", "/")[:80]} for a in items]
    head = (f"어댑터(Adapters) {len(items)}개 중 마지막 수집이 수집 주기의 3배 넘게 지난 것 {len(old)}개, 수집 시각 기록이 없는 것 {len(never)}개입니다"
            "(late by over three intervals / no time recorded). 오래된 순.")
    return _fitted(svc, "어댑터(Adapters)", head, rows, budget, op.op_id)


def _fitted(svc, label: str, head: str, rows, budget: Optional[int], op_id: str) -> Dict[str, Any]:
    from .tools import wire_len                       # tools imports this module
    cap = budget or svc.config.max_response_chars

    def render(k):
        return _reply(svc._reply_with_table(head + (" " + paging.rest_note(k, len(rows)) if k < len(rows) else ""), rows[:k]), op_id=op_id)
    k = len(rows)
    while k > 1 and wire_len(render(k)) > cap:
        k -= 1
    paging.remember(label, rows, k, svc.config.paging)
    return render(k)


async def own_version(svc) -> Optional[Dict[str, Any]]:
    """Operations 자신의 버전과 노드 상태. 플릿의 vCenter·NSX·ESXi 버전이었다. / Operations' own version and node; the fleet's was given."""
    ver, node = svc.index.get("getCurrentVersionOfServer"), svc.index.get("getNodeStatus")
    if ver is None:
        return None
    got = await svc.invoke_api(ver.op_id, budget=20_000)
    v = got.get("data") if not svc._read_failed(got) and isinstance(got.get("data"), dict) else {}
    # Every version part may be 0: absent, not falsy, is what is left out. / 0 도 값이다.
    number = ".".join(str(v[k]) for k in ("major", "minor", "minorMinor", "patch") if v.get(k) is not None)
    said = v.get("releaseName") or number
    if said:
        line = f"VCF Operations 버전은 {said}" + (f" (build {v['buildNumber']})" if v.get("buildNumber") is not None else "") + " 입니다."
    else:
        line = "VCF Operations 의 버전을 읽지 못했습니다(version not read)."
    st = await svc.invoke_api(node.op_id, budget=20_000) if node is not None else {"error": "no_op"}
    s = st.get("data") if not svc._read_failed(st) and isinstance(st.get("data"), dict) else {}
    line += (f" 응답한 노드의 상태(node status)는 {s['status']} 입니다. 다른 노드는 이 API 가 알려 주지 않아 읽지 않았습니다(other nodes not read)." if s.get("status")
             else " 노드 상태는 읽지 못했습니다(node status not read).")
    return _reply(line, op_id=ver.op_id)


async def alerts_than(svc, op, days: int) -> Dict[str, Any]:
    """두 기간에 시작한 알림 수. 최근 7일의 목록이었다. / Alerts started in each of the two periods; the last week's list was given."""
    from .tools import _as_records                    # tools imports this module
    now, counts, full = int(time.time() * 1000), [], False
    for back in (1, 0):
        body = {"activeOnly": False, "startTimeRange": {"startTime": now - (back + 1) * days * DAY, "endTime": now - back * days * DAY}}
        out = await svc.invoke_api(op.op_id, query={"pageSize": svc._ALERT_PAGE}, body=body, budget=5_000_000)
        failed = svc._alert_read_failed(out)
        if failed is not None:
            return failed
        rows = [a for a in _as_records(out.get("data")) if isinstance(a, dict)]
        full = full or len(rows) >= svc._ALERT_PAGE
        n = {}
        for a in rows:
            level = str(a.get("criticality") or "-").upper()
            level = "INFORMATION" if level == "INFO" else level
            n[level] = n.get(level, 0) + 1
        counts.append((len(rows), n))
    (before, b), (after, a) = counts
    span = "24시간" if days == 1 else f"{days}일"
    ago, late = f"그 앞 {span}", f"최근 {span}"
    if full:
        head = (f"{late} 알림은 {after}건, {ago}은 {before}건까지 읽었습니다. 한 번에 읽는 {svc._ALERT_PAGE:,}건이 가득 차 늘었는지 줄었는지는 단정하지 않습니다(page full, not compared).")
    else:
        diff = after - before
        head = (f"{late}에 시작한 알림은 {after}건, {ago}은 {before}건으로 " + (f"{abs(diff)}건 {'늘었습니다' if diff > 0 else '줄었습니다'}" if diff else "같습니다")
                + "(by start time, 해소된 알림 포함 -- resolved included).")
    order = [lv for lv in _LEVELS if lv in a or lv in b] + sorted((set(a) | set(b)) - set(_LEVELS))
    rows = [{"심각도(Severity)": lv, f"{ago}": b.get(lv, 0), f"{late}": a.get(lv, 0), "차이(Change)": f"{a.get(lv, 0) - b.get(lv, 0):+d}"} for lv in order]
    return _reply(svc._reply_with_table(head, rows), op_id=op.op_id)


def of_nsx(alert: Dict[str, Any], record: Dict[str, Any]) -> bool:
    """NSX 의 객체이거나 이름에 NSX 가 든 알림인가. / On an NSX object, or named after NSX."""
    return bool(str(record.get("adapter") or "").upper().startswith("NSX") or re.search(r"(?<![a-z])nsx", str(alert.get("alert") or ""), re.I))


async def picked(svc, alerts, pick):
    """(고른 알림, 뺀 수, 실패 이유). 종류를 읽지 못하면 고르지 않는다. / (those picked, how many left out, why it failed)."""
    from .tools import _as_records                    # tools imports this module
    ids, known = sorted({a["resourceId"] for a in alerts if a.get("resourceId")}), {}
    for i in range(0, len(ids), 500):
        got = await svc.invoke_api("getResources", query={"resourceId": ids[i:i + 500]}, limit=500, budget=2_000_000)
        why = svc._read_failed(got)
        if why:
            return alerts, 0, why
        known.update({(r.get("id") or r.get("identifier")): r for r in _as_records(got.get("data"))})
    kinds = {k for w in pick.without for k in svc._ALERT_KIND_SET.get(w, (w,))}

    def wanted(a) -> bool:
        record = known.get(a.get("resourceId")) or {}
        if pick.nsx:
            return of_nsx(a, record)
        return record.get("kind") not in kinds and not ("NSX" in pick.without and of_nsx(a, record))
    kept = [a for a in alerts if wanted(a)]
    return kept, len(alerts) - len(kept), ""


async def iops(svc, ko: str, objs, items, n: int, values, unused: str = "") -> Optional[Dict[str, Any]]:
    """읽기와 쓰기 IOPS 의 합이 큰 순서로 n 개. 이름 순 표였다. / The n largest by read plus write IOPS; the table was in name order."""
    keys = [a["key"] for a in items]
    failed = {rid for rid, _ in getattr(values, "failed", set())}
    read = {rid: [values[rid].get(k) for k in keys] for rid in objs if rid not in failed}
    whole = {rid: v for rid, v in read.items() if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)}
    if not whole:
        return None
    both = len(items) > 1
    order = sorted(whole, key=lambda rid: (-sum(whole[rid]), str(objs[rid])))[:n]
    names = [a["name"].split("|")[-1] for a in items]
    rows = [dict({"이름(Name)": str(objs[rid])}, **({"합계(Total IOPS)": round(sum(whole[rid]), 2)} if both else {}), **dict(zip(names, whole[rid]))) for rid in order]
    head = (f"{ko} {'읽기+쓰기 IOPS 합' if both else names[0]} 현재(current) 상위 {len(rows)}개입니다. 대상: 값이 있는 {len(whole)}개 (전체 {len(objs)}개"
            + (f", 읽지 못한 {len(failed & set(objs))}개" if failed & set(objs) else "") + ")." + (" " + unused if unused else ""))
    return _reply(svc._reply_with_table(head, rows), attributes=keys)


def names_said(request: str):
    """문장에 있는 이름들. / The names in the sentence."""
    return list(dict.fromkeys(sum(scope.candidates(request or ""), [])))


# ---- the password of one node or account (159, 12-29) ------------------------------------------------------------------------------------------------
# 문장 전체가 아는 낱말일 때만 읽는다: 모르는 낱말이 하나라도 남으면("Avi admin", "윈도우 서버", "30일 안에", "만료된", "esx01~esx05") 전의 요약이다.
# Read only where every word is known. With one left over (another product, a state, a period, a range) the summary stays as it was.
_ACCOUNT_WORDS = re.compile(
    r"(?:비밀번호|패스워드|비번|암호|passwords?)(?:들)?|만료(?:일|일자|날짜|시점|기한)?|언제(?:까지|야|예요|인지|인가요)?|의|은|는|이|가|을|를|며칠|남았(?:어요?|나요?|니|지)|계정|유저|사용자|노드|장비|accounts?|users?|날짜|정보|vcf"
    r"|(?:좀|알려줘요?|알려주세요|알려|보여줘요?|보여주세요|보여|줘요?|주세요|확인|확인해|조회|조회해)|뭐야|expiry|expires?|expiration|dates?|for|of|on|the|when|does|do|will|show|me|what|is", re.I)
_DUE_ASKED = re.compile(r"만료(?:돼요?|되나요?|되니|되지|되는지|됩니까|될까)", re.I)
_JOSA = re.compile(r"(?<=.)(?:이랑|에서|은|는|이|가|을|를|의|과|와|랑|하고|도)$")
_IP = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_HOST_SHAPED = re.compile(r"(?=[a-z0-9.-]*[0-9-])[a-z][a-z0-9-]*[a-z0-9](?:\.[a-z0-9-]+)*", re.A)
_NO_HOST = re.compile(r"(?:d|top|day|days)-?\d+|(?:vcf|nsx|nsx-t|esxi|vsphere|v)-?\d[\d.]*|[a-z]+-?\d+\.\d[\d.]*|.*(?:cl|cluster|dc|ds)-?\d+(?:-.*)?|.*datastore.*", re.I)
_A_SPAN = re.compile(r"([a-z][a-z-]*?)\d+-(?:\1)?\d+")          # "esx01-esx05", "esx01-05": 이름 하나인지 범위인지 모른다 / one name or a range, it is not known
_FQDN_SPAN = re.compile(r"([a-z][a-z-]*?)\d+(?:\.[a-z0-9-]+)+-\1\d+(?:\.[a-z0-9-]+)*")          # "esx01.lab.example-esx05.lab.example"
# 앞에 쓴 비밀번호일 수 있는 꼴("summer-2026", "hello1234", "passw0rd-1"): 목록에 없으면 되풀이하지 않는다. / May be the password itself: in no row, it is not repeated.
_LIKE_A_PASSWORD = re.compile(r"[a-z]+[-_]?\d{4,}|.*(?:passw|p[a4@]ss|secret|qwer|asdf).*|.*[a-z]{3}\d[a-z]{2}.*")
_LOGIN = re.compile(r"root|admin|administrator|audit|consoleuser|maintenanceadmin", re.I)
# (문장의 말, 구성 요소의 이름). 표에 그런 이름이 없으면 이 랩이 어떻게 적는지 모르므로 요약으로. / With no row so labelled, how it is written here is not known: the summary.
_COMPONENTS = ((r"operations\s+for\s+logs", r"logs?\b"), (r"nsx(?:-t)?\s+(?:edge|엣지)", r"nsx.*edge"), (r"nsx(?:-t)?\s+(?:manager|매니저)", r"nsx.*manager"), (r"(?:vcf\s+)?operations(?!\s+for)", r"(?:vcf )?operations"),
               (r"sddc[\s-]*(?:manager|매니저)", r"sddc.*"), (r"vcenter(?:\s+server)?|브이센터|vcsa", r"vcenter.*"), (r"nsx(?:-t)?", r"nsx.*"), (r"esxi?(?:\s*호스트)?", r"esxi?.*"))


class Accounts(NamedTuple):
    """물은 노드·계정과 그에 맞는 줄, 목록에 없는 말. / The rows of the nodes and accounts asked, and the words found in none."""
    said: List[str]
    rows: List[Dict[str, Any]]
    missing: List[str]
    near: List[str]
    hidden: str = ""                # 되풀이하지 않는 이름이 목록에 없다는 한 줄 / the line for a name that is in no row and is not repeated
    unknown: List[str] = []         # 노드로 읽었으나 목록에 없는 이름 / read as nodes, in no row


def _login(a: Dict[str, Any]) -> set:
    user = str(a.get("userName") or "").lower()
    return {user, user.split("@")[0]} - {""}


def _component(a: Dict[str, Any]) -> str:
    return str(a.get("displayApplianceType") or a.get("appliance") or "").lower().replace("_", " ").strip()


def _on_node(a: Dict[str, Any], word: str) -> bool:
    fqdn = str(a.get("applianceFqdn") or "").lower()
    return bool(fqdn) and word in (fqdn, fqdn if _IP.fullmatch(fqdn) else first_label(fqdn))


def accounts_asked(request: str, name: str, accts: List[Dict[str, Any]]) -> Optional[Accounts]:
    """"ks-ops root 비밀번호 만료일" 의 노드와 계정. 문장 전체를 읽지 못했으면 None(전의 요약). 만료가 가까운 5개만 보여 물은 노드가 없는데 그렇다는 말이 없었다.
    The nodes and accounts asked, None unless the whole sentence is read: the summary as before. Its five nearest rows left the node asked out with no word of it."""
    said = (request or "").strip()
    if len(said) > shapes.LONGEST or not re.search(r"만료|expir", said, re.I):
        return None
    text = re.sub(r"[?？!~.]+\s*$", "", said) if not re.search(r"[!~]\S", said) else said
    if re.search(r"언제", text):
        text = _DUE_ASKED.sub(" ", text)
    part = next(((label, m[0]) for pattern, label in _COMPONENTS if (m := re.search(rf"(?<![\w가-힣.-]){pattern}(?:의)?(?![\w.-])", text, re.I))), None)
    if part:
        text = text.replace(part[1], " ", 1)
    words = [w for w in ([] if kind_argument(name) else name.split()) + re.split(r"[\s,]+", text) if w]
    nodes: List[str] = []
    users, missing = [], []
    logins = set().union(*(_login(a) for a in accts)) if accts else set()
    asked_of_password = False
    for n, raw in enumerate(words):
        word = next((w for w in (raw, _JOSA.sub("", raw)) if _ACCOUNT_WORDS.fullmatch(w)), None)
        if word is not None:
            asked_of_password = asked_of_password or bool(re.match(r"비밀|패스|비번|암호|pass", word, re.I))
            continue
        raw = _JOSA.sub("", raw)
        word = raw.lower()
        after = n + 1 < len(words) and bool(re.match(r"계정|유저|사용자|account|user", words[n + 1], re.I))
        if word == "호스트" and (nodes or missing):
            continue
        if any(_on_node(a, word) for a in accts):
            nodes.append(word)
        elif _LOGIN.fullmatch(word) or word in logins or after and re.fullmatch(r"(?=.*[-_@\d])[a-z][\w.@-]*", word, re.A) and raw in (word, raw.upper()):
            users.append(word)
        elif (_IP.fullmatch(word) or _HOST_SHAPED.fullmatch(word) and not _NO_HOST.fullmatch(first_label(word)) and not _A_SPAN.fullmatch(first_label(word)) and not _NO_HOST.fullmatch(word)) and raw in (word, raw.upper()) and not asked_of_password:
            missing.append(word)        # 비밀번호라는 말 뒤의 것은 사용자가 친 비밀번호일 수 있어 되풀이하지 않는다 / behind the password word it may be the password itself: never repeated
        else:
            return None
    if not nodes and not users and not missing:
        return None
    if any(_FQDN_SPAN.fullmatch(w) for w in missing):
        return None
    nowhere = [*missing, *(u for u in users if u not in logins and not _LOGIN.fullmatch(u))]
    secret = [w for w in nowhere if _LIKE_A_PASSWORD.fullmatch(w)]
    if secret and not nodes:
        some = "이름들은" if len(nowhere) > 1 else "이름은"
        return Accounts([], [], [], [], hidden=f"말씀하신 {some} 비밀번호 관리 목록에 없습니다(not found).")
    missing, users = [w for w in missing if w not in secret], [u for u in users if u not in secret]
    # The node that was found is still answered; the other word is only counted, it may be a password.
    absent = missing + ([f"말씀하신 다른 이름 {len(secret)}개의"] if secret else [])
    if nodes or missing:
        rows = [a for a in accts if any(_on_node(a, w) for w in nodes)]
        if part and any(not re.search(part[0], _component(a)) for a in rows):
            return None                 # "ks-ops NSX admin": 노드와 제품이 어긋난다 / the node is not of that product
    elif part:
        rows = [a for a in accts if re.fullmatch(part[0], _component(a)) or part[0].startswith("logs") and re.search(part[0], _component(a))]
        if not rows:
            return None
        absent += [f"{part[1].strip().lower()} 의 {u}" for u in users if not any(u in _login(a) for a in rows)]
    else:
        rows = list(accts)
        absent += [u for u in users if u not in logins]
    for w in nodes:
        absent += [f"{w} 의 {u}" for u in users if not any(_on_node(a, w) and u in _login(a) for a in accts)]
    if users:
        rows = [a for a in rows if _login(a) & set(users)]

    def close(word: str) -> List[str]:
        """"esx5" 와 "esx05", "ks-vcs9" 와 "ks-vcs9-mgmt". / Written nearly so."""
        def plain(w: str) -> str:
            return re.sub(r"0+(?=\d)", "", re.sub(r"[-_]", "", first_label(w)))
        names = dict.fromkeys(str(a.get("applianceFqdn") or "") for a in accts)
        return [] if _IP.fullmatch(word) else [f for f in names if f and not _IP.fullmatch(f) and (plain(f.lower()) == plain(word) or f.lower().startswith(first_label(word)))]
    return Accounts([*nodes, *users], rows, absent, list(dict.fromkeys(sum(map(close, missing), [])))[:3], unknown=missing)


def accounts(svc, asked: Accounts, accts: List[Dict[str, Any]], now: int, budget: Optional[int], op_id: str, whole: bool = True) -> Dict[str, Any]:
    from .tools import wire_len
    rows = sorted(asked.rows, key=lambda a: a["expiryDate"] if isinstance(a.get("expiryDate"), (int, float)) and a["expiryDate"] > 0 else float("inf"))
    there = f"VCF 비밀번호 계정 {len(accts)}개" + ("" if whole else "까지만 읽은 목록")
    absent = (f"{scope.few(asked.missing)} 계정은 Operations 의 Fleet 비밀번호 관리에 없습니다(not found, {there})." if asked.missing else "")
    if asked.near:
        absent += f" 비슷한 이름: {', '.join(asked.near)}."
    who = " ".join(asked.said)
    if not rows:
        return _reply(absent or f"{who} 계정은 {there} 가운데 없습니다(not found).", op_id=op_id, accounts=0)

    def when(a) -> str:
        due = a.get("expiryDate")
        return svc._kst(due)[:10] if isinstance(due, (int, float)) and due > 0 else "미설정(no expiry)"

    def left(a) -> str:
        due = a.get("expiryDate")
        if not isinstance(due, (int, float)) or due <= 0:
            return "-"
        days = (due - now) // DAY
        if days == 0:
            return "오늘 만료됨" if str(a.get("status") or "").upper() == "EXPIRED" else "1일 미만"
        return f"{days}일"
    one = rows[0]
    head = (f"{one.get('applianceFqdn') or '-'} {one.get('userName') or '-'} 의 비밀번호 만료일은 {when(one)} 입니다" + (f"(남은 일수 {left(one)})." if left(one) != "-" else ".")
            if len(rows) == 1 else f"{who} 의 비밀번호 계정 {len(rows)}개입니다. 만료일이 가까운 순서입니다(soonest first).")

    def render(n: int) -> Dict[str, Any]:
        cut = f" 표시 {n}개 / 전체 {len(rows)}개." if n < len(rows) else ""
        table = ["| 만료일(Expiry) | 남은 일수(Days) | 구성 요소(Component) | FQDN | 계정(Account) | 상태(Status) |", "|---|---|---|---|---|---|"]
        return _reply("\n\n".join([" ".join(w for w in (head + cut, absent) if w), "\n".join(table + [
            f"| {when(a)} | {left(a)} | {a.get('displayApplianceType') or a.get('appliance') or '-'} | {a.get('applianceFqdn') or '-'} | {a.get('userName') or '-'} | {a.get('status') or '-'} |"
            for a in rows[:n]])]), op_id=op_id, accounts=len(rows))
    n, cap = len(rows), budget or svc.config.max_response_chars
    while n > 1 and wire_len(render(n)) > cap:
        n -= 1
    return render(n)
