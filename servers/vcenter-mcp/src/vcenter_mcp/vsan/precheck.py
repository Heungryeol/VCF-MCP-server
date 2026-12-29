"""vcenter_query's vSAN maintenance-mode pre-check answer.

"esx08 을 유지보수 모드로 넣으면 데이터 이동량과 소요 시간은?" runs vCenter's
Data Migration Pre-check (VsanResourceCheckSystem) for that host and answers
with the data to move, the capacity before and after on the other hosts, and
the objects that would become inaccessible or non-compliant. Moved here from
the separate vsan-mcp module (2026-10-15): the model already sends these
questions to vcenter_query / ops_query, and one tool fewer is lighter for a
16K model.

Rules from the module it came from, kept: a failed check is a failure, not
"0 GB"; vSAN gives no duration and none is invented (an admin-set assumed
speed only gives an estimate that says so); the reply fits the response cap.

Settings (env, read once): VSAN_ALLOW_PRECHECK (true), VSAN_PRECHECK_WAIT
(45 s, 5..240), VSAN_PRECHECK_REUSE_MINUTES (15), VSAN_TIMEOUT (300 s, per
request and for the whole call), VSAN_ASSUMED_RESYNC_MBPS (0 = no estimate).
The vCenter address and account are this server's own (VC_*).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .maintenance import asks_for_precheck_on_vcenter
from ..vc_client import failure_text, scrub_text
from .vc import MODES, VsanError, VsanVc

GB = 1024 ** 3

MODE_LABEL = {"ensureObjectAccessibility": "접근성 보장(Ensure accessibility)",
              "evacuateAllData": "전체 데이터 이동(Full data migration)",
              "noAction": "데이터 이동 없음(No data migration)"}


VSAN_NO_PAGING = ("vSAN 사전 점검 답은 한 번에 끝납니다(no paging). 더 보려면 호스트 이름이나 모드(전체 데이터 이동 등)로 "
                  "다시 물어보세요(ask again with a host or mode).")


def asks_for_precheck(request: str) -> bool:
    """Is this vcenter_query sentence the vSAN maintenance-mode pre-check?"""
    return asks_for_precheck_on_vcenter(request)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    # A typo ("200MB") must not break a pre-check that already ran (review 2026-10-15).
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    """What VsanVc reads: this server's vCenter account plus the VSAN_* knobs."""
    vc_host: str = ""
    vc_user: str = ""
    vc_password: str = field(default="", repr=False)
    vc_verify_ssl: bool = True
    vc_ca_bundle: str = ""
    timeout: float = 300.0
    allow_precheck: bool = True
    precheck_wait: int = 45
    precheck_reuse_minutes: int = 15
    max_response_chars: int = 2800
    assumed_resync_mbps: float = 0.0

    @classmethod
    def from_vcenter(cls, config) -> "Settings":
        allow = os.getenv("VSAN_ALLOW_PRECHECK", "").strip().lower()
        return cls(
            vc_host=getattr(config, "vc_host", ""), vc_user=getattr(config, "vc_user", ""),
            vc_password=getattr(config, "vc_password", ""),
            vc_verify_ssl=bool(getattr(config, "vc_verify_ssl", True)),
            vc_ca_bundle=getattr(config, "vc_ca_bundle", None) or "",
            timeout=float(max(10, _env_int("VSAN_TIMEOUT", 300))),
            allow_precheck=allow not in ("0", "false", "no", "off"),
            precheck_wait=max(5, min(240, _env_int("VSAN_PRECHECK_WAIT", 45))),
            precheck_reuse_minutes=max(0, _env_int("VSAN_PRECHECK_REUSE_MINUTES", 15)),
            max_response_chars=int(getattr(config, "max_response_chars", 2800) or 2800),
            assumed_resync_mbps=max(0.0, _env_float("VSAN_ASSUMED_RESYNC_MBPS", 0.0)),
        )


def wire_len(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, indent=2))


def _gb(value) -> str:
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value / GB:.1f}"


def _host_token(text: str) -> str:
    """The host named in the sentence. Prefer a host-like token: the first one
    is often the cluster or the server model ("ks-mgmt-cl01 에서 esx08 ...",
    "R760 서버 esx08", review 2026-10-15). An IP counts too."""
    low = (text or "").lower()
    ip = re.search(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", low)
    names = []
    for m in re.finditer(r"(?<![a-z0-9.-])[a-z][a-z0-9-]*\d[a-z0-9.-]*", low):
        tok = m.group(0).rstrip(".")
        if not re.fullmatch(r"(?:top|bottom|x|pcie|gen|vsphere|vsan|vcf|ftt|raid)\d+[a-z]?", tok):
            names.append(tok)
    hostlike = [t for t in names if re.search(r"esx|host|node|srv", t)]
    if hostlike:
        return hostlike[0]
    if ip:                                  # "ks-vcf01 의 10.0.0.5 호스트": the IP is the host
        return ip.group(0)
    plain = [t for t in names if not re.search(r"(?:^|-)cl(?:uster)?\d|cluster|^r\d{3,4}$", t)]
    return plain[0] if plain else ""


def _mode(text: str) -> str:
    low = (text or "").lower()
    if re.search(r"전체\s*데이터|모든\s*데이터|full\s*data|evacuat|완전\s*이동", low):
        return "evacuateAllData"
    if re.search(r"이동\s*없|no\s*data|noaction|no action", low):
        return "noAction"
    return "ensureObjectAccessibility"


def _table(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return ""
    cols = list(rows[0])
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return "\n".join(out)


class VsanPrecheck:
    """The pre-check answer for vcenter_query. Opens its own pyVmomi session
    (the vSAN endpoint) on first use; nothing happens until a question asks."""

    def __init__(self, settings: Settings, vc: Optional[Any] = None):
        self.config = settings
        self.vc = vc or VsanVc(settings)

    @classmethod
    def from_config(cls, config) -> "VsanPrecheck":
        return cls(Settings.from_vcenter(config))

    async def aclose(self) -> None:
        closer = getattr(self.vc, "close", None)
        if closer:
            await closer()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _fail(detail: str, reply: str) -> Dict[str, Any]:
        return {"error": "query_failed", "detail": detail, "suggested_reply": reply,
                "note": "Reply with `suggested_reply` only.", "used": {"source": "vsan pre-check"}}

    def _ok(self, head: str, rows: List[Dict[str, Any]], rest: List[str], used: Dict[str, Any]) -> Dict[str, Any]:
        """head, the table of `rows`, then the `rest` blocks, within the cap.

        Too big: drop table rows from the end; still too big at one row (long
        vSAN messages), cut the other blocks. The first line says what was cut.
        """
        cap = self.config.max_response_chars

        def build(first: str, shown: List[Dict[str, Any]], blocks: List[str]) -> Dict[str, Any]:
            reply = "\n\n".join([first] + [b for b in [_table(shown)] + blocks if b])
            return {"status": "ok", "ok": True, "reply": reply, "used": used,
                    "note": "Print `reply` verbatim, all tables. One call answered it."}
        out = build(head, rows, rest)
        keep = len(rows)
        while keep > 1 and wire_len(out) > cap:
            keep -= 1
            out = build(head + f" 표시(shown) {keep}/{len(rows)}.", rows[:keep], rest)
        if wire_len(out) > cap:
            first = head + (f" 표시(shown) {keep}/{len(rows)}." if keep < len(rows) else "") + " 일부 생략(cut)."
            blocks = [b for b in rest if b]
            while blocks:
                over = wire_len(build(first, rows[:keep], blocks)) - cap
                if over <= 0:
                    break
                i = max(range(len(blocks)), key=lambda j: len(blocks[j]))
                cut = len(blocks[i]) - over - 10        # room for " ..."
                blocks[i] = blocks[i][:cut].rstrip() + " ..." if cut > 40 else ""
                blocks = [b for b in blocks if b]
            out = build(first, rows[:keep], blocks)
        return out

    # ------------------------------------------------------------ pre-check
    async def precheck(self, request: str, name: str = "", mode: str = "", lead: str = "") -> Dict[str, Any]:
        """`lead`: a line in front of the finished check's first line, measured with it."""
        target = (name or "").strip() or _host_token(request)
        if not target:
            return self._fail("no host named",
                              "어느 호스트인지 이름이 필요합니다(예: 'esx08 유지보수 모드 데이터 이동량').")
        mode = mode if mode in MODES else _mode(request)
        try:
            got = await self.vc.precheck(target, mode)
        except VsanError as exc:
            # Scrubbed and clipped, in the reply too (#764 K-57, review R805-3): a VsanError's text is meant to be
            # shown, but one built from a vCenter fault carries whatever that fault said.
            why = scrub_text(exc, self.config.vc_user, self.config.vc_password)
            return self._fail(why, f"vSAN 사전 점검 실패(pre-check failed): {why}.")
        except Exception as exc:            # noqa: BLE001 - say it failed, never "0 GB"
            return self._fail(failure_text(exc, self.config.vc_user, self.config.vc_password),
                              f"vSAN 사전 점검 실패(pre-check failed): {type(exc).__name__}. "
                              "확인할 곳(Where to check): vCenter 연결(brcm-setup check), vSAN 사용 클러스터인지.")
        if not got.get("found"):
            hosts = ", ".join(got.get("hosts") or [])[:300]
            return self._fail(f"no host {target}",
                              f"호스트 '{target}' 를 vCenter 에서 찾지 못함. 호스트(hosts): {hosts}. "
                              "다른 도메인의 호스트면 도메인 이름을 함께 물어보기(name the domain).")
        host, label = got["host"], MODE_LABEL[mode]
        state = got.get("state")
        if got.get("error") and state != "failed":
            return self._fail(got["error"], f"'{host}' 사전 점검 불가: {got['error']}.")
        if state == "failed":
            return self._fail(str(got.get("error")), f"'{host}' vSAN 사전 점검 실패(failed): {got.get('error')}.")
        if state == "running":
            return {"status": "ok", "ok": True,
                    "used": {"vcenter": "VsanResourceCheckSystem.PerformResourceCheck (running)"},
                    "reply": (f"'{host}' 유지보수 모드({label}) 사전 점검 진행 중(running), 작업(task) "
                              f"{got.get('task') or '-'}. 같은 질문을 다시 하면 결과를 읽어 옴(새 점검 없음)."),
                    "note": "Print `reply` verbatim."}
        if state == "busy":
            return self._fail(f"another check is running: {got.get('other')}",
                              f"'{host}' 사전 점검을 시작하지 않음: 같은 클러스터에서 다른 점검 진행 중"
                              f"({got.get('other')}). 끝난 뒤 다시 물어보기.")
        if state == "disabled":
            return self._fail("VSAN_ALLOW_PRECHECK=false and no usable stored result",
                              f"'{host}' 사전 점검 결과 없음" + ("(마지막 점검 실패)" if got.get("last_failed") else "")
                              + ". 이 서버는 점검 실행이 꺼져 있음(VSAN_ALLOW_PRECHECK=false). "
                              "vCenter > 클러스터 > 모니터 > vSAN > Data Migration Pre-check 에서 실행.")
        age = got.get("age_minutes")
        when = ("방금 실행(fresh)" if state == "fresh"
                else "시각을 알 수 없는 저장된 결과(stored result, time unknown)" if age is None
                else f"{age}분 전 결과(stored result)")
        move = got.get("data_to_move")
        head = (f"{lead + ' ' if lead else ''}'{host}' 유지보수 모드({label}) vSAN 사전 점검: 옮길 데이터(data to move) {_gb(move)} GB, "
                f"재동기화(resync) {_gb(got.get('data_to_resync'))} GB, 상태(status) {got.get('status') or '-'}. "
                f"{when}.")
        # Duration: vSAN does not give one. Only an admin-set assumed speed
        # turns the size into an estimate, and the line says it is assumed.
        speed = self.config.assumed_resync_mbps
        if isinstance(move, (int, float)) and speed > 0:
            minutes = move / (speed * 1024 * 1024) / 60
            head += f" 소요 시간: 추정 약 {minutes:.0f}분(가정 속도 {speed:g} MB/s 기준, estimate)."
        else:
            head += " 소요 시간(duration): vSAN 이 제공하지 않음(not provided)."
        rows = []
        for fd in got.get("fault_domains") or []:
            for h in (fd.get("hosts") or [fd]):
                rows.append({"호스트/결함 도메인(Host/FD)": h.get("name") or fd.get("name") or "-",
                             "사용 / 용량 지금(Used / cap GB now)":
                                 f"{_gb(h.get('usedCapacity'))} / {_gb(h.get('capacity'))}",
                             "점검 후(after)":
                                 f"{_gb(h.get('postOperationUsedCapacity'))} / {_gb(h.get('postOperationCapacity'))}",
                             "추가 필요(more needed GB)": _gb(h.get("additionalRequiredCapacity"))})
        facts = (f"접근 불가가 될 객체(inaccessible): {got.get('inaccessible', 0)}개, "
                 f"정책 위반이 될 객체(non-compliant): {got.get('noncompliant', 0)}개"
                 + (f", vSAN 상태(health): {got['health']}" if got.get("health") else "") + ".")
        msgs = "; ".join(m for m in got.get("messages") or [] if m)
        rest = [facts, f"메시지(messages): {msgs}" if msgs else ""]
        # Say which vSAN calls made this answer: a fresh one ran a check (a task in vCenter).
        calls = ("VsanResourceCheckSystem.PerformResourceCheck + GetResourceCheckStatus" if state == "fresh"
                 else "VsanResourceCheckSystem.GetResourceCheckStatus")
        return self._ok(head, rows, rest, {"vcenter": calls, "cluster": got.get("cluster"), "mode": mode})
