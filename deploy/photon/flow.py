"""brcm-setup flow: line up an agent conversation with the tool calls behind it.

    brcm-setup flow chat.txt                      # Open WebUI "Export chat (.txt)"
    brcm-setup flow chat.json                     # Open WebUI "Export chat (.json)": with times
    brcm-setup flow --webui https://webui.lab --key sk-... --chat <chat id or URL>
    brcm-setup flow chat.txt --journal --since "2026-10-16 02:00"   # calls from before flow.jsonl

For every user turn it prints the question, each tool call the gateway saw
(tool, arguments as the model passed them, hand-over/fleet route, time, what
came back) and the answer the user saw, then flags what went wrong:

  NO_CALL      the model answered without calling a tool (it may have made it up)
  REWORDED     the model passed a different sentence than the user asked
  REFERS_BACK  "이 오류", "그 VM", "...도": the server does not see earlier turns
  SAME_AS_PREV the tool returned the same answer as an earlier turn (the narrower
               question was not narrowed)
  ADDED        lines in the answer that are not in the tool's reply (the model's own)
  CHANGED      reply lines the model reworded (joined, shortened) instead of copying
  ERROR        the tool answered with an error / no route
  ZERO_LINES   a log answer with 0 lines (often an object that sends no logs)
  EMPTY        the user saw no answer
  UNREAD       (--webui) the saved chat could not be read: nothing above was judged

Calls come from the gateway's flow log (BRCM_FLOW_LOG, default
/var/lib/brcm-mcp/flow.jsonl): question, route and answer. For a chat older
than the flow log, --journal reads the "CALL" lines of journalctl instead
(tool and arguments only). A chat export without times is matched by the
sentence the model passed; with times (JSON export, --webui) by time.
Calls made by brcm-setup ask (X-BRCM-Raw) are left out.
"""
from __future__ import annotations

import argparse
import difflib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

DEFAULT_LOG = "/var/lib/brcm-mcp/flow.jsonl"


@dataclass
class Turn:
    question: str
    answer: str = ""
    ts: Optional[float] = None           # when the user asked, if the export says
    answer_ts: Optional[float] = None    # when the answer was saved, if the export says
    calls: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------- the chat
def turns_from_text(text: str) -> List[Turn]:
    """Open WebUI's .txt export: "### USER" / "### ASSISTANT" blocks."""
    turns: List[Turn] = []
    role, buf = None, []

    def flush():
        body = "\n".join(buf).strip()
        if role == "USER":
            turns.append(Turn(question=body))
        elif role == "ASSISTANT" and turns:
            turns[-1].answer = (turns[-1].answer + "\n" + body).strip()
    for line in text.splitlines():
        m = re.match(r"^###\s+(USER|ASSISTANT)\s*$", line.strip())
        if m:
            flush()
            role, buf = m.group(1), []
        else:
            buf.append(line)
    flush()
    return turns


def _message_text(m: Dict[str, Any]) -> str:
    # Same folder; reads Open WebUI 0.10's output items. No silent fallback to
    # `content`: 0.10 leaves it empty and every answer would read as EMPTY.
    from ask import message_text
    return message_text(m)


def turns_from_chat(chat: Dict[str, Any]) -> List[Turn]:
    """Open WebUI chat JSON (export or /api/v1/chats/<id>): the current branch, with times."""
    chat = chat.get("chat", chat)
    history = chat.get("history") or {}
    messages = history.get("messages") or {}
    if messages:
        # Walk back from the current message so edits and regenerations do not double turns.
        path, cur = [], history.get("currentId")
        while cur and cur in messages:
            path.append(messages[cur])
            cur = messages[cur].get("parentId")
        ordered = list(reversed(path))
    else:
        ordered = chat.get("messages") or []
    turns: List[Turn] = []
    for m in ordered:
        ts = m.get("timestamp")
        ts = float(ts) / (1000.0 if ts and float(ts) > 1e11 else 1.0) if ts else None
        if m.get("role") == "user":
            turns.append(Turn(question=str(m.get("content") or "").strip(), ts=ts))
        elif m.get("role") == "assistant" and turns:
            turns[-1].answer = (turns[-1].answer + "\n" + _message_text(m)).strip()
            turns[-1].answer_ts = ts
    return turns


def chat_end(chat: Any) -> Optional[float]:
    """When the chat was last saved (Open WebUI's `updated_at`, seconds or milliseconds), or None."""
    if isinstance(chat, list):
        chat = chat[0] if chat else {}
    if not isinstance(chat, dict):
        return None
    raw = chat.get("updated_at")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value / (1000.0 if value > 1e11 else 1.0) if value > 0 else None


def fetch_chat(base: str, key: str, chat: str, insecure: bool) -> Dict[str, Any]:
    import ssl
    import urllib.parse
    import urllib.request
    chat_id = chat.rstrip("/").split("/")[-1]
    ctx = ssl._create_unverified_context() if insecure else None
    req = urllib.request.Request(f"{base.rstrip('/')}/api/v1/chats/{urllib.parse.quote(chat_id)}",
                                 headers={"Authorization": f"Bearer {key}"})
    from ask import open_url                 # the key must not follow a redirect to another host
    with open_url(req, 60, ctx) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------- the calls
def calls_from_flow_log(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and not r.get("raw_client"):
                    rows.append(r)
    rows.sort(key=lambda r: r.get("ts") or 0)
    return rows


_CALL = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+\s+\S+: CALL (\S+) (\{.*?)\s*$")
_CALL_ERR = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+\s+\S+: CALL (\S+) -> error: (.*)$")
_HANDOVER = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+\s+\S+: handover: (.*)$")
# journalctl -o short-iso puts the journal's own time, with its UTC offset, in front.
_JOURNAL_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d\d:?\d\d|Z)\s")


def _line_ts(line: str, logged: str) -> float:
    """Epoch seconds of a journal line.

    The journal's own stamp carries its offset, so it is right in any time zone.
    Without it (-o cat lines), the gateway's logging asctime is the VM's local
    time -- the same zone journalctl and when() read --since in. It was read as
    UTC, so on a VM not in UTC every call fell outside the window (review S1).
    """
    m = _JOURNAL_TS.match(line)
    if m:
        from datetime import datetime
        off = m.group(2).replace("Z", "+0000").replace(":", "")
        return datetime.strptime(m.group(1) + off, "%Y-%m-%dT%H:%M:%S%z").timestamp()
    return time.mktime(time.strptime(logged, "%Y-%m-%d %H:%M:%S"))


def calls_from_journal(lines: List[str]) -> List[Dict[str, Any]]:
    """The access log's "CALL <tool> {args}" lines (no answers) and hand-overs."""
    rows: List[Dict[str, Any]] = []

    for line in lines:
        m = _CALL.search(line)
        if m:
            try:
                args = json.loads(m.group(3))
            except ValueError:
                # The access log cuts arguments at 600 characters ("..."): take the request out.
                got = re.search(r'"request":\s*"((?:[^"\\]|\\.)*)', m.group(3))
                if not got:
                    continue
                args = {"request": json.loads('"' + got.group(1).rstrip("\\") + '"')}
            stamp = _line_ts(line, m.group(1))
            # Shown in UTC with "Z", like the flow log's own "time".
            rows.append({"ts": stamp, "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(stamp)) + "Z",
                         "tool": m.group(2), "args": args, "routes": [], "result": {}})
            continue
        m = _CALL_ERR.search(line)
        if m and rows and rows[-1]["tool"] == m.group(2):
            rows[-1]["result"] = {"error": m.group(3)[:300]}
            continue
        m = _HANDOVER.search(line)
        if m and rows:
            rows[-1]["routes"].append("handover " + m.group(2)[:200])
    return rows


def read_journal(since: str, until: str = "") -> List[str]:
    # short-iso, not cat: each line then carries the journal's time with its
    # offset, so the calls' times do not depend on the VM's time zone. Not
    # --utc: that would also make journalctl read --since/--until as UTC.
    cmd = ["journalctl", "-u", "brcm-mcp", "--no-pager", "-o", "short-iso"]
    if since:
        cmd += ["--since", since]
    if until:
        cmd += ["--until", until]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return out.stdout.splitlines()


# ---------------------------------------------------------------- matching
def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", (text or "").lower())


def _similar(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


GAP_SECONDS = 20          # calls of one turn come seconds apart; people read for longer
TAIL_SECONDS = 180        # the last turn's calls: until its answer (or this long after the question)
# A chat's own last save ends its window. lab159 asks 30 questions in 30 one-turn chats, about 5 s apart, and the
# 180 s tail gave every chat the calls of the next thirty: each row of the 11-11 VKS run read ERROR, REWORDED and
# ZERO_LINES from other questions. Open WebUI stamps `updated_at` when the answer is saved (ask saves it whole).
END_MARGIN = 5


def _bursts(calls: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    out: List[List[Dict[str, Any]]] = []
    for c in calls:
        if out and (c.get("ts") or 0) - (out[-1][-1].get("ts") or 0) <= GAP_SECONDS:
            out[-1].append(c)
        else:
            out.append([c])
    return out


def _best_session(turns: List[Turn], calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The MCP session whose calls look most like this chat; others are other chats (QA F1/F3).
    PAIS may open a session per call (or none): then the sessions say nothing and all stay."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for c in calls:
        by.setdefault(c.get("session") or "", []).append(c)
    if len(by) <= 1 or sum(1 for v in by.values() if len(v) > 1) == 0:
        return calls

    def score(cs):
        return sum(1 for t in turns if any(_similar(t.question, str(c.get("args", {}).get("request", ""))) >= 0.72
                                           for c in cs))
    best = max(by.values(), key=lambda cs: (score(cs), len(cs)))
    return best if score(best) else calls


def _align(turns: List[Turn], bursts: List[List[Dict[str, Any]]]) -> List[Optional[int]]:
    """Pair turns with call bursts in order (Needleman-Wunsch, no gap cost): a pair is
    worth 0.5 plus how alike the question and the passed sentence are, so a reworded
    call still pairs with its own turn instead of joining the one before (QA F2)."""
    n, m = len(turns), len(bursts)

    def sim(i, j):
        return 0.5 + max(_similar(turns[i].question, str(c.get("args", {}).get("request", ""))) for c in bursts[j])
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], sim(i, j) + best[i + 1][j + 1])
    pairs: List[Optional[int]] = [None] * n
    i = j = 0
    while i < n and j < m:
        if abs(best[i][j] - (sim(i, j) + best[i + 1][j + 1])) < 1e-9:
            pairs[i] = j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def window(calls: List[Dict[str, Any]], since: Optional[float], until: Optional[float]) -> List[Dict[str, Any]]:
    return [c for c in calls if (since is None or (c.get("ts") or 0) >= since)
            and (until is None or (c.get("ts") or 0) <= until)]


def chat_until(turns: List[Turn], saved: Optional[float]) -> float:
    """The end of a timed chat's window: the last turn's tail, cut at the chat's own last save when that save holds
    the last turn's answer. Not when the answer is empty: nothing was saved after the question then (ask saves only
    text it streamed), so `updated_at` is the chat's creation and the cut would drop the turn's own calls."""
    last = turns[-1]
    until = max(last.ts + TAIL_SECONDS, (last.answer_ts or 0) + 30)
    if saved and saved > last.ts + 1 and (last.answer or "").strip():
        until = min(until, saved + END_MARGIN)
    return until


def attach(turns: List[Turn], calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Give each turn the calls the model made for it.

    With times (JSON export, --webui): a call belongs to the turn whose question
    came before it and whose answer it precedes (plus a margin), inside the chat's
    own span. Without: the calls are cut into bursts (a gap of GAP_SECONDS) and the
    bursts paired with the turns in order. Either way only the session that looks
    like this chat is kept, and the caller limits the time (--since/--until).
    """
    calls = _best_session(turns, sorted(calls, key=lambda c: c.get("ts") or 0))
    if turns and all(t.ts for t in turns):
        for k, t in enumerate(turns):
            # Up to where the next turn's window starts (its question less the same
            # 2 s margin); ending at the question itself gave a call in those 2 s
            # to both turns (false REWORDED / SAME_AS_PREV). The last turn up to
            # TAIL_SECONDS (Open WebUI may stamp the answer when it was created,
            # not when it was finished).
            end = turns[k + 1].ts - 2 if k + 1 < len(turns) else max(t.ts + TAIL_SECONDS, (t.answer_ts or 0) + 30)
            t.calls = [c for c in calls if t.ts - 2 <= (c.get("ts") or 0) < end]
        used = {id(c) for t in turns for c in t.calls}
        return [c for c in calls if id(c) not in used]
    bursts = _bursts(calls)
    pairs = _align(turns, bursts)
    for t, j in zip(turns, pairs):
        t.calls = bursts[j] if j is not None else []
    # Not pinned on a neighbour: listed apart, so a reader sees them (QA F2).
    return [c for j, b in enumerate(bursts) if j not in pairs for c in b]


# ---------------------------------------------------------------- findings
# "…도 확인" counts only after a name-like word: not 온도, 속도, 정도 (QA).
_REFERS_BACK = re.compile(r"(?:^|\s)(?:이|그|저|위|앞)\s*(?:오류|에러|알람|알림|경고|것|거|객체|vm|호스트|문제|이슈|항목)"
                          r"|(?:^|\s)(?:이|그)거|[a-z0-9가-힣]+(?<![온속정밀강빈각])도\s*(?:확인|보여|알려)", re.I)
_TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}")
NEXT_TITLE = "이어서 물어볼 만한 것"      # gateway plain.NEXT_TITLE without the colon (deploy cannot import it)


def _reply_of(call: Dict[str, Any]) -> str:
    res = call.get("result") or {}
    return str(res.get("reply") or res.get("suggested_reply") or "")


def _lines(text: str) -> List[str]:
    out = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or _TABLE_RULE.match(s):
            continue
        if s.startswith(NEXT_TITLE):
            break
        out.append(s)
    return out


def findings(turns: List[Turn]) -> List[List[str]]:
    # Without any call on record (no flow log yet) "no call" says nothing.
    have_calls = any(t.calls for t in turns)
    seen: Dict[str, int] = {}
    report: List[List[str]] = []
    for n, t in enumerate(turns, 1):
        flags: List[str] = []
        if not t.answer.strip() or t.answer.strip() == "(empty answer)":
            flags.append("EMPTY: 사용자에게 답이 없음")
        if not t.calls and have_calls:
            flags.append("NO_CALL: 이 질문에 도구 호출이 없음 -- 모델이 도구 없이 답함(지어냈을 수 있음)")
        if _REFERS_BACK.search(t.question):
            flags.append("REFERS_BACK: 앞 턴을 가리키는 질문 -- 서버는 이전 턴을 모르므로 모델이 대상을 "
                         "request/name 에 써야 함")
        for c in t.calls:
            req = str(c.get("args", {}).get("request", ""))
            if req and _similar(req, t.question) < 0.72:
                flags.append(f"REWORDED: 모델이 넘긴 문장 '{req[:80]}'")
            res = c.get("result") or {}
            if res.get("error"):
                flags.append(f"ERROR: {c.get('tool')} -> {res.get('error')} {str(res.get('suggested_reply') or res.get('detail') or '')[:120]}")
            reply = _reply_of(c)
            if re.search(r"(?<!\d)0줄", reply):
                flags.append(f"ZERO_LINES: {c.get('tool')} 가 로그 0줄 -- 자체 로그가 없는 객체(스위치·포트그룹 등)일 수 있음")
            key = _norm(reply)[:400]
            if key and len(key) > 40:
                if key in seen and seen[key] != n:
                    flags.append(f"SAME_AS_PREV: {seen[key]}번 턴과 같은 답 -- 질문이 좁혀지지 않음")
                seen.setdefault(key, n)
        if t.calls and t.answer.strip():
            replies = "\n".join(_reply_of(c) for c in t.calls)
            if replies.strip():
                known = {_norm(x) for x in _lines(replies)}
                extra = [x for x in _lines(t.answer) if _norm(x) not in known
                         and not any(_norm(x) and _norm(x) in k for k in known)]
                # Reworded reply lines (joined, English dropped) are a change, not an addition.
                changed = [x for x in extra if any(difflib.SequenceMatcher(None, _norm(x), k).ratio() >= 0.75
                                                   for k in known)]
                added = [x for x in extra if x not in changed]
                if added:
                    flags.append(f"ADDED: 도구 답에 없는 문장 {len(added)}개 -- 모델이 덧붙임: "
                                 + " / ".join(a[:90] for a in added[:3]))
                if changed:
                    flags.append(f"CHANGED: 도구 답을 바꿔 옮긴 줄 {len(changed)}개: "
                                 + " / ".join(c[:90] for c in changed[:2]))
        report.append(flags)
    return report


def render(turns: List[Turn], source: str, left: Optional[List[Dict[str, Any]]] = None) -> str:
    have_results = any((c.get("result") or {}) for t in turns for c in t.calls)
    flags = findings(turns)
    out = [f"# brcm-flow {time.strftime('%Y-%m-%d %H:%M:%S')} -- {len(turns)} turn(s), "
           f"{sum(len(t.calls) for t in turns)} call(s); calls from {source}"]
    if not any(t.calls for t in turns):
        out.append(f"# note: no call from {source} matched this chat -- check --since/--until or the log")
    elif not have_results:
        out.append("# note: calls carry no answers (journal) -- SAME_AS_PREV / ADDED cannot be judged")
    for n, (t, fl) in enumerate(zip(turns, flags), 1):
        out.append(f"\n=== [{n}] Q: {t.question}")
        for c in t.calls:
            args = c.get("args") or {}
            name = f" name={args['name']}" if args.get("name") else ""
            out.append(f"  CALL {c.get('time', '')} {c.get('tool')}{name} request={json.dumps(args.get('request', ''), ensure_ascii=False)}"
                       + (f" ({c['ms']} ms)" if "ms" in c else ""))
            for r in c.get("routes") or []:
                out.append(f"    route: {r}")
            res = c.get("result") or {}
            used = res.get("used")
            if used:
                out.append(f"    used: {json.dumps(used, ensure_ascii=False)[:200]}")
            head = _reply_of(c) or res.get("headline") or res.get("json") or ""
            if res.get("error"):
                out.append(f"    error: {res['error']}")
            if head:
                first = str(head).strip().splitlines()[0][:200]
                out.append(f"    returned: {first}" + (f" ... ({res.get('chars')} chars)" if res.get("chars") else ""))
        ans = t.answer.strip().splitlines()
        out.append(f"  ANSWER: {ans[0][:200] if ans else '(empty)'}" + (f" ... ({len(t.answer)} chars)" if len(ans) > 1 else ""))
        for f in fl:
            out.append(f"  ! {f}")
    if left:
        out.append(f"\n=== calls in the window that no turn took ({len(left)}): another chat, or a turn's extra call")
        for c in left[:20]:
            out.append(f"  CALL {c.get('time', '')} {c.get('tool')} request="
                       f"{json.dumps((c.get('args') or {}).get('request', ''), ensure_ascii=False)[:120]}")
    counts: Dict[str, int] = {}
    for fl in flags:
        for f in fl:
            k = f.split(":", 1)[0]
            counts[k] = counts.get(k, 0) + 1
    out.append("\n# summary: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no findings"))
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="brcm-setup flow", description=__doc__.splitlines()[0])
    p.add_argument("chat", nargs="?", help="Open WebUI chat export (.txt or .json)")
    p.add_argument("--webui", help="Open WebUI base URL, with --key and --chat")
    p.add_argument("--key", default=os.environ.get("BRCM_ASK_WEBUI_KEY", ""))
    p.add_argument("--chat", dest="chat_id", help="chat id or URL (https://webui/c/<id>)")
    p.add_argument("--insecure", action="store_true")
    p.add_argument("--log", default=os.environ.get("BRCM_FLOW_LOG") or DEFAULT_LOG, help="the gateway's flow log")
    p.add_argument("--journal", action="store_true", help="take calls from journalctl (for chats before the flow log)")
    p.add_argument("--since", default="", help="calls from this time on (the VM's local time, as `date` shows it, e.g. '2026-10-16 02:00')."
                   " Default for a .txt export: the last --hours")
    p.add_argument("--until", default="", help="calls up to this time (same form)")
    p.add_argument("--hours", type=float, default=6, help="a .txt export has no times: look this many hours back (default 6)")
    p.add_argument("-o", "--out", help="report file (default ~/test/brcm-flow-<time>.txt)")
    args = p.parse_args(argv)

    if args.webui:
        if not (args.key and args.chat_id):
            p.error("--webui needs --key and --chat")
        from ask import BAD_KEY, bad_key, chat_unread, moved
        if bad_key(args.key):
            p.error(BAD_KEY)
        # Said as a flag lab159 collects: a chat that could not be read has no NO_CALL either, and silence would
        # read as "the tool was called".
        try:
            fetched = fetch_chat(args.webui, args.key, args.chat_id, args.insecure)
            why = chat_unread(fetched)
        except urllib.error.HTTPError as exc:
            why = f"HTTP {exc.code}{moved(exc.code)}"
        except (ValueError, RecursionError):
            why = "JSON 아님(이 Open WebUI 판에 없는 경로일 수 있음)"
        except (OSError, http.client.HTTPException) as exc:
            why = f"연결 실패({type(exc).__name__})"
        if why:
            print(f"UNREAD: 저장된 채팅을 읽지 못함 -- {why}")
            return 1
        turns, saved = turns_from_chat(fetched), chat_end(fetched)
    elif args.chat:
        with open(args.chat, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        try:
            data = json.loads(raw)
            data = data[0] if isinstance(data, list) and data else data
            turns, saved = turns_from_chat(data), chat_end(data)
        except ValueError:
            turns, saved = turns_from_text(raw), None
    else:
        p.error("give a chat export file, or --webui/--key/--chat")
    if not turns:
        print("flow: no user turns found in the chat")
        return 1
    def when(text):
        # Local time, as journalctl reads the same text and as _line_ts reads asctime.
        return time.mktime(time.strptime(text.strip()[:16], "%Y-%m-%d %H:%M")) if text.strip() else None
    since, until = when(args.since), when(args.until)
    if since is None and not all(t.ts for t in turns):
        since = time.time() - args.hours * 3600           # QA F1: not yesterday's same sentences
    if all(t.ts for t in turns):
        since = since if since is not None else turns[0].ts - 5
        until = until if until is not None else chat_until(turns, saved)
    def journal():
        # "@<epoch>" is systemd's own time form: no time-zone guess.
        return calls_from_journal(read_journal(args.since or (f"@{int(since)}" if since else ""),
                                               args.until or (f"@{int(until)}" if until else "")))
    if args.journal:
        calls, source = journal(), "journalctl"
    else:
        calls, source = window(calls_from_flow_log(args.log), since, until), args.log
        if not calls and all(t.ts for t in turns):
            # A chat from before the flow log (lab 2026-10-16: the first report came out
            # empty): its times say where to look in the journal, so look there.
            calls, source = journal(), "journalctl (no flow-log calls in this chat's time)"
        elif not calls:
            print(f"flow: {args.log} has no calls in this time -- for an older chat use "
                  "--journal --since 'YYYY-MM-DD HH:MM' (the VM's local time)")
    left = attach(turns, window(calls, since, until))
    text = render(turns, source, left)
    print(text)
    out_dir = os.path.expanduser(os.environ.get("BRCM_ASK_DIR") or "~/test")
    out_path = args.out or os.path.join(out_dir, time.strftime("brcm-flow-%Y%m%d-%H%M%S.txt"))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(f"\nreport saved: {out_path}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
