"""Ask the running gateway (or the agent) questions and save the answers to a file.

    brcm-setup ask ops_query "vSAN 재동기화 진행 상황 알려줘"
    brcm-setup ask ops_query "esx08 유지보수 모드 데이터 이동량" --name esx08
    brcm-setup ask -f /opt/brcm-mcp/deploy/photon/questions/logs-vsan.txt
    brcm-setup ask -f questions.txt --webui https://webui.lab --key sk-... --model <agent id>

Tool mode (default) opens an MCP session like Private AI Services and calls the
named tool, so the gateway's hand-over (ops_query -> vcenter_query for the vSAN
pre-check, -> logs_*) runs exactly as it does for the agent. It shows what the tools
answer; it does not show which tool the model would pick, or how it rewords.

Open WebUI mode (--webui) asks the agent itself: each question becomes a new
chat in the key owner's Open WebUI (title "[ask] <question>"), answered by the
model with the agent's tools run on the server, the way Open WebUI's
"Backend-Controlled API Flow" documents it (chats/new with an empty assistant
message, then chat/completions with chat_id + id + stream). The answer is read
back from the saved chat, so the screen, the file and the UI show the same
text, tool-call blocks included. Tools: the model's own toolIds, or
--tool-ids (an MCP server is "server:mcp:<id>").

Question file: one per line, "tool | question" or "tool | question | name";
in --webui mode the tool column is ignored. "#" starts a comment. A question
starting with ">" continues the chat of the question before it (--webui: the
demo's follow-ups -- "나머지 보여줘", "3번 구성도" -- in one conversation, the
way the model sees them on stage; admin, 2026-10-29). Answers go to
the screen and to ~/test/brcm-ask-<time>.txt (BRCM_ASK_DIR, or -o), the file to send back.
Stdlib only, like selftest.py.
"""
from __future__ import annotations

import argparse
import glob
import html
import http.client
import os
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple

from selftest import env_value, rpc


class Mcp:
    def __init__(self, env: str, host: str, timeout: float):
        port = env_value(env, "MCP_PORT") or "8080"
        path = env_value(env, "MCP_PATH") or "/mcp"
        token = env_value(env, "MCP_API_TOKEN")
        scheme = env_value(env, "MCP_API_TOKEN_SCHEME") or "Apikey"
        self.url = f"http://{host}:{port}{path}"
        self.timeout = timeout
        # X-BRCM-Raw: the gateway sends finished replies to the model as plain
        # text; this tool mode reads the JSON underneath (used, error, handover).
        self.headers = {"Content-Type": "application/json", "X-BRCM-Raw": "1",
                        "Accept": "application/json, text/event-stream"}
        if token:
            self.headers["Authorization"] = f"{scheme} {token}"
        self.next_id = 10

    def open(self) -> None:
        session, _ = rpc(self.url, self.headers, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "brcm-ask", "version": "1"}}}, self.timeout)
        if session:
            self.headers["Mcp-Session-Id"] = session
        rpc(self.url, self.headers, {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.timeout)

    def call(self, tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
        self.next_id += 1
        _, got = rpc(self.url, self.headers, {
            "jsonrpc": "2.0", "id": self.next_id, "method": "tools/call",
            "params": {"name": tool, "arguments": args}}, self.timeout)
        if not got:
            return {"error": "empty response"}
        if "error" in got:
            return {"error": got["error"].get("message", str(got["error"]))}
        result = got.get("result") or {}
        if result.get("structuredContent"):
            data = result["structuredContent"]
            # FastMCP wraps a non-object return as {"result": ...}.
            data = data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data
            return data if isinstance(data, dict) else {"reply": json.dumps(data, ensure_ascii=False)}
        texts = [c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text"]
        joined = "\n".join(texts)
        if result.get("isError"):
            return {"error": joined or "tool error"}       # unknown tool, bad arguments
        try:
            return json.loads(joined)
        except ValueError:
            return {"reply": joined}


# Where Open WebUI answers its follow-up task (the chips under an answer). Up to 0.13 it is under /api/v1/tasks; 0.14 moved
# the background generations (titles, follow-ups, tags) under /api/v1/system_model and made /api/v1/tasks a to-do list,
# so the old path is a 404 there (open-webui 0.14.3 main.py and routers/system_model.py, #1142). The first that answers
# is kept for the rest of the run.
FOLLOW_UP_PATHS = ("/api/v1/tasks/follow_up/completions", "/api/v1/system_model/follow_up/completions")


class NotJson(ValueError):
    """Open WebUI answers a GET it has no route for with its own web page and a 200, so a path that moved in a newer
    version shows up as HTML, not as a 404 (SPAStaticFiles in its main.py, 0.10.2 and 0.14.3)."""


def bad_key(key: str) -> bool:
    """A character no HTTP header takes. http.client refuses it by raising the header's value -- the key -- and that
    message would go to the screen and the answer file."""
    return re.search(r"[^\x20-\x7e]", key or "") is not None


BAD_KEY = "the Open WebUI key holds a line break or a non-ASCII letter; copy it again (not shown here)"


class SameHost(urllib.request.HTTPRedirectHandler):
    """urllib repeats the Authorization header to wherever a redirect points, so the key would go to a login page's
    host. A redirect is followed on the same host only: the same port, or the http -> https step a proxy adds."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        port = {"http": 80, "https": 443}
        same = (old.scheme, old.port or port.get(old.scheme)) == (new.scheme, new.port or port.get(new.scheme))
        upgraded = old.scheme == "http" and new.scheme == "https" and (new.port or 443) == 443
        if old.hostname != new.hostname or not (same or upgraded):
            return None                 # reported as the redirect's own status
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def moved(code: int) -> str:
    """What to do about a redirect SameHost did not follow."""
    return " -- 다른 주소로 넘김: Open WebUI 주소(BRCM_WEBUI)에 최종 주소를 적을 것" if 300 <= code < 400 else ""


def open_url(req: urllib.request.Request, timeout: float, context: Optional[ssl.SSLContext] = None):
    handlers = [SameHost()] + ([urllib.request.HTTPSHandler(context=context)] if context else [])
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def chat_unread(got: Any) -> str:
    """Why a saved chat cannot be read, or "" when it has the shape _answer reads."""
    if not isinstance(got, dict):
        return "응답이 채팅 객체가 아님"
    chat = got.get("chat")
    if not isinstance(chat, dict):
        return "chat 칸 없음"
    history = chat.get("history")
    messages = history.get("messages") if isinstance(history, dict) else None
    flat = chat.get("messages")
    if messages is not None and not isinstance(messages, dict):
        return "history.messages 모양이 다름"
    if not messages and not (isinstance(flat, list) and flat):
        return "메시지 없음(history.messages·messages)"
    return ""


class WebUI:
    """One Open WebUI chat per question, saved where the UI shows it."""

    def __init__(self, base: str, key: str, model: str, tool_ids: List[str], timeout: float,
                 context: Optional[ssl.SSLContext] = None):
        self.base, self.model, self.timeout = base.rstrip("/"), model, timeout
        self.context = context
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        self.tool_ids = tool_ids
        self.last_debug = ""
        self.last_chat = ""
        self.follow_up_paths = list(FOLLOW_UP_PATHS)
        # Why the last follow_ups() returned None. None alone reads as "no chips" to lab159, and a "#next!" (a chip
        # must not be offered) then passed on a 401 or a disabled task (#1145 QA F2): the file has to say "not read".
        self.chips_unread = ""
        self.delete_failed: Dict[str, int] = {}     # why a delete did not happen -> how many chats

    def _req(self, method: str, path: str, body: Optional[dict] = None):
        data = json.dumps(body).encode() if body is not None else None
        return open_url(urllib.request.Request(self.base + path, data, self.headers, method=method),
                        self.timeout, self.context)

    def _json(self, method: str, path: str, body: Optional[dict] = None) -> Any:
        with self._req(method, path, body) as response:
            kind = response.headers.get_content_type()
            raw = response.read().decode("utf-8", "replace")
        try:
            return json.loads(raw or "null")
        except (ValueError, RecursionError):
            raise NotJson(f"{method} {path}: JSON 이 아닌 응답({kind[:40]}) -- 이 Open WebUI 판에 없는 경로일 수 있음") from None

    def follow_ups(self, chat_id: str, question: str, answer: str) -> Optional[List[str]]:
        """The chips Open WebUI shows under the answer, or None when it shows none (task off, call failed).

        The PAIS pipe takes the "이어서 물어볼 만한 것:" list out of the answer (HIDE_NEXT_LIST) and gives it
        back to Open WebUI's follow-up task, so the saved answer has no list and only this call shows what
        the user is offered (admin, 2026-11-11: the follow-ups are judged with the answer). The completion
        itself turns the automatic task off (background_tasks) -- this asks for it once, explicitly.
        """
        body = {"model": self.model, "chat_id": chat_id,
                "messages": [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]}
        self.chips_unread = ""
        got = None
        paths = list(self.follow_up_paths)
        codes: List[str] = []                     # every path's: "405" alone hid the first one's 404 "Model not found" (#1149 P3-3)
        for i, path in enumerate(paths):
            try:
                got = self._json("POST", path, body)
            except urllib.error.HTTPError as exc:
                codes.append(str(exc.code))
                if exc.code in (404, 405) and i + 1 < len(paths):
                    continue                      # maybe not this Open WebUI's path: try the next, forget nothing
                return self._unread(f"HTTP {', '.join(codes)}")
            except ValueError:
                return self._unread("JSON 아님")
            except (urllib.error.URLError, OSError) as exc:
                # The class only: a URLError's reason can carry the host, and nothing here needs more than "it broke".
                return self._unread(f"연결 실패({type(exc).__name__})")
            except http.client.HTTPException as exc:
                # A cut-off body (IncompleteRead) or a garbled status line (BadStatusLine): not an OSError, so it ran
                # out of the run before (#1149 QA F3). Its message is the server's bytes -- the class name only.
                return self._unread(f"HTTP 응답 깨짐({type(exc).__name__})")
            if i:
                self.follow_up_paths = paths[i:]  # a later path answered: this Open WebUI's from now on
            break
        if not isinstance(got, dict) or not got.get("choices"):
            # Open WebUI's own words for the task switched off; anything else the server said is not copied (it is
            # the server's text, and the file goes to a PR comment).
            detail = str(got.get("detail") or "") if isinstance(got, dict) else ""
            return self._unread("후속 질문 생성 꺼짐(disabled)" if "disabled" in detail.lower() else "choices 없음")
        choices = got["choices"]
        first = choices[0] if isinstance(choices, list) else "not a list"
        message = (first or {}).get("message") if isinstance(first, (dict, type(None))) else "not an object"
        if not isinstance(message, (dict, type(None))):
            # choices as a dict or a list of strings raised KeyError / AttributeError out of the run (#1149 QA F3).
            return self._unread("응답 모양 이상")
        content = (message or {}).get("content") or ""
        found = re.search(r"\{.*\}", content, re.S) if isinstance(content, str) else None
        try:
            parsed = json.loads(found.group(0)) if found else None
        except (ValueError, RecursionError):
            parsed = None                       # "{bad}": braces, but not JSON
        if not isinstance(parsed, dict):
            return self._unread("칩 JSON 아님")
        chips = parsed.get("follow_ups")
        if not isinstance(chips, list):
            return self._unread("follow_ups 목록 없음")
        return [c.strip() for c in chips if isinstance(c, str) and c.strip()]

    def _unread(self, why: str) -> None:
        self.chips_unread = why
        return None

    def model_tools(self) -> List[str]:
        # The browser sends the agent's attached tools; an API caller must too.
        try:
            got = self._json("GET", f"/api/v1/models/model?id={urllib.parse.quote(self.model)}")
        except (urllib.error.URLError, OSError, ValueError):
            return []
        return list(((got or {}).get("meta") or {}).get("toolIds") or [])

    @staticmethod
    def _answer(got: Any, uid: str, aid: str) -> Dict[str, Any]:
        """The assistant reply to our question, wherever the server saved it.

        The placeholder id is the documented place, but with the PAIS pipe the
        placeholder stayed empty while the UI showed the answer (lab,
        2026-10-15): the reply was saved as another message. Take the
        placeholder when it has text, else the newest assistant message under
        our question, else the thread's current message.
        """
        chat = (got or {}).get("chat") or {}
        history = chat.get("history") or {}
        messages = dict(history.get("messages") or {})
        for m in chat.get("messages") or []:          # the flat list some versions update
            if isinstance(m, dict) and m.get("id"):
                messages.setdefault(m["id"], m)
        mine = messages.get(aid) or {}
        if message_text(mine) or mine.get("error"):
            return mine
        replies = [m for m in messages.values() if m.get("role") == "assistant"
                   and m.get("id") != aid and m.get("parentId") in (uid, None) and message_text(m)]
        if replies:
            return max(replies, key=lambda m: m.get("timestamp") or 0)
        current = messages.get(history.get("currentId") or "") or {}
        return current if current.get("role") == "assistant" else mine

    @staticmethod
    def _shape(got: Any, uid: str, aid: str) -> str:
        chat = (got or {}).get("chat") if isinstance(got, dict) else None
        if not isinstance(chat, dict):
            return f"not a chat: {str(got)[:300]}"
        history = chat.get("history") or {}
        rows = []
        for m in list((history.get("messages") or {}).values()) + list(chat.get("messages") or []):
            if not isinstance(m, dict):
                continue
            tag = "ours-q" if m.get("id") == uid else "ours-a" if m.get("id") == aid else "other"
            kinds = [str(x.get("type")) for x in m.get("output") or [] if isinstance(x, dict)]
            rows.append(f"{tag} {m.get('role')} id={str(m.get('id'))[:8]} parent={str(m.get('parentId'))[:8]} "
                        f"len={len(m.get('content') or '')} done={m.get('done')} keys={','.join(sorted(m))[:120]}"
                        + (f" output={kinds[:8]} text={len(message_text(m))}" if "output" in m else ""))
        top = ",".join(sorted(k for k in chat if k not in ("history", "messages")))
        return (f"top keys={top}; currentId={str(history.get('currentId'))[:8]}; "
                f"{len(rows)} message entries\n    " + "\n    ".join(rows[:12]))

    def delete(self, chat_id: str) -> bool:
        why = ""
        try:
            if self._json("DELETE", f"/api/v1/chats/{chat_id}") is not False:
                return True
            why = "지우지 않았다고 답함(false)"
        except urllib.error.HTTPError as exc:
            # 404 is "already gone", which the closing line says of every chat it did not delete.
            why = "" if exc.code == 404 else f"HTTP {exc.code}"
        except ValueError:
            why = "JSON 아님"
        except (urllib.error.URLError, OSError) as exc:
            why = f"연결 실패({type(exc).__name__})"
        if why:
            self.delete_failed[why] = self.delete_failed.get(why, 0) + 1
        return False

    def _earlier_turns(self, history: Dict[str, Any]) -> Tuple[List[Dict[str, str]], str]:
        """The chat's turns so far as completion messages, oldest first, and its current message id:
        the user messages up the parent chain from currentId, each with its answer -- the placeholder
        when it has text, else the newest assistant message under it (the PAIS pipe leaves the
        placeholder empty and saves the reply beside it, so the chain alone has no answers in it)."""
        messages = history.get("messages") or {}
        parent = history.get("currentId") or ""
        earlier: List[Dict[str, str]] = []
        seen = parent
        while seen and seen in messages:
            m = messages[seen]
            if m.get("role") == "user":
                reply = self._answer({"chat": {"history": history}}, seen, (m.get("childrenIds") or [""])[0])
                if message_text(reply):
                    earlier.append({"role": "assistant", "content": compact_tool_calls(message_text(reply))})
                earlier.append({"role": "user", "content": str(m.get("content") or "")})
            seen = m.get("parentId") or ""
        return list(reversed(earlier)), parent

    def _new_chat(self, question: str, user: Dict[str, Any], bot: Dict[str, Any]) -> str:
        """A new chat holding the question and the empty assistant placeholder; its id."""
        title = "[ask] " + (question if len(question) <= 60 else question[:57] + "...")
        chat = self._json("POST", "/api/v1/chats/new", {"chat": {
            "title": title, "models": [self.model], "messages": [dict(user, parentId=None), bot],
            "history": {"currentId": bot["id"], "messages": {user["id"]: dict(user, parentId=None), bot["id"]: bot}}}})
        if not isinstance(chat, dict) or not chat.get("id"):
            raise ValueError(f"chats/new returned no chat id: {str(chat)[:200]}")
        return chat["id"]

    def ask(self, question: str, continue_chat: str = "") -> Tuple[str, str]:
        """Ask in a new chat, or -- `continue_chat` (a chat id) -- as the next turn of that chat:
        the question is appended under the chat's current message and the whole conversation
        goes with the completion, so the model answers "나머지 보여줘" with the earlier turns in view."""
        if not continue_chat:
            self.last_chat = ""                  # a failed create must not re-record the last chat
        now = int(time.time())
        uid, aid = str(uuid.uuid4()), str(uuid.uuid4())
        user = {"id": uid, "role": "user", "content": question, "timestamp": now,
                "models": [self.model], "childrenIds": [aid]}
        bot = {"id": aid, "role": "assistant", "content": "", "parentId": uid, "childrenIds": [],
               "model": self.model, "modelName": self.model, "modelIdx": 0, "done": False,
               "timestamp": now + 1}
        turns = [{"role": "user", "content": question}]
        if continue_chat:
            chat_id = continue_chat
            before = self._json("GET", f"/api/v1/chats/{chat_id}")
            if chat_unread(before):
                # Asked without its earlier turns, a "나머지 보여줘" gets an answer to something else.
                raise ValueError(f"이어 물을 채팅을 읽지 못함 -- {chat_unread(before)}")
            history = before["chat"].get("history") or {"messages": {}}
            earlier, parent = self._earlier_turns(history)
            turns = earlier + turns
            messages = history.setdefault("messages", {})
            user["parentId"] = parent or None
            if parent in messages:
                messages[parent].setdefault("childrenIds", []).append(uid)
            messages[uid], messages[aid] = user, bot
            history["currentId"] = aid
            # The update merges the top level only: the whole history goes back (see below).
            self._json("POST", f"/api/v1/chats/{chat_id}", {"chat": {"history": history}})
        else:
            chat_id = self._new_chat(question, user, bot)
            self.last_chat = chat_id
        body = {"chat_id": chat_id, "id": aid, "model": self.model, "stream": True,
                "user_message": dict(user, parentId=user.get("parentId")),
                "messages": turns,
                "background_tasks": {"title_generation": False, "tags_generation": False,
                                     "follow_up_generation": False},
                "features": {"code_interpreter": False, "web_search": False,
                             "image_generation": False, "memory": False}}
        if self.tool_ids:
            body["tool_ids"] = self.tool_ids
        streamed, first = [], b""
        with self._req("POST", "/api/chat/completions", body) as response:
            kind = response.headers.get("Content-Type", "")
            for raw in response:                 # SSE: the tool loop runs while this streams
                if len(first) < 600:
                    first += raw
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                try:
                    chunk = json.loads(line[5:])
                except ValueError:
                    continue
                choice = (chunk.get("choices") or [{}])[0] if isinstance(chunk, dict) else {}
                streamed.append((choice.get("delta") or choice.get("message") or {}).get("content") or "")
        self.last_debug = f"completion {kind}: {first[:600].decode('utf-8', 'replace')}"
        # A pipe model (the PAIS agents) may answer in the background: the HTTP
        # call ends with a task id and the reply lands in the chat later, so
        # wait on the saved message, not on the stream (lab, 2026-10-15: every
        # answer was empty after a 5 s wait).
        saved, last, still, deadline = "", None, 0, time.monotonic() + self.timeout
        unread, unread_polls = "", 0
        while time.monotonic() < deadline:
            got = self._json("GET", f"/api/v1/chats/{chat_id}")
            unread = chat_unread(got)
            if unread:
                # The question was saved before the completion, so a chat without messages is one this cannot
                # read, not one still being answered: a few looks, not the whole timeout for every question.
                unread_polls += 1
                if unread_polls >= 3:
                    break
                time.sleep(3)
                continue
            msg = self._answer(got, uid, aid)
            saved = message_text(msg)
            if msg.get("error"):
                saved = saved or f"[error] {msg['error']}"
                break
            if saved and msg.get("done") is True:
                break
            # A tool call can pause the text for a while (the pre-check waits up to
            # 45 s); a tool block still marked done="false" is never the end.
            running = 'type="tool_calls"' in saved and 'done="false"' in saved
            still = still + 1 if saved and saved == last and not running else 0
            if still >= 4:
                break
            last = saved
            time.sleep(3)
        if not saved and not unread:
            # What the server saved, so an empty answer can be explained: every
            # message with its role, parent, length and done flag (lab
            # 2026-10-15: the PAIS pipe answer was in the UI but not found here).
            self.last_debug += "\n  saved chat: " + self._shape(got, uid, aid)
        text = saved or "".join(streamed)
        if unread and not text:
            return (f"[error] ChatUnread: 저장된 채팅을 읽지 못함 -- {unread} (GET /api/v1/chats/<id>)",
                    f"{self.base}/c/{chat_id}" + ("  (이어서)" if continue_chat else ""))
        if text and not saved and not unread:                   # keep the UI and the file the same
            # The update merges only the top level of the chat: send the whole
            # history back, or the question and currentId are lost.
            current = ((self._json("GET", f"/api/v1/chats/{chat_id}") or {}).get("chat") or {})
            history = current.get("history") or {"messages": {uid: dict(user, parentId=None)}}
            history.setdefault("messages", {})[aid] = dict(bot, content=text, done=True)
            history["currentId"] = aid
            self._json("POST", f"/api/v1/chats/{chat_id}", {"chat": {"history": history}})
        return text or "(empty answer)", f"{self.base}/c/{chat_id}" + ("  (이어서)" if continue_chat else "")


# The heading the products put over their follow-up questions (gateway plain.NEXT_TITLE).
NEXT_TITLE = "이어서 물어볼 만한 것:"
# The line in place of the chips when Open WebUI's follow-up task could not be read: "(칩 읽지 못함: HTTP 401)".
# scripts/lab159.py (CHIPS_UNREAD) reads the same words.
CHIPS_UNREAD = "(칩 읽지 못함: "
_SKIP_OUTPUT = {"function_call_output", "tool_result", "tool_call_output", "reasoning", "web_search_call"}


def message_text(m: Dict[str, Any]) -> str:
    """An assistant message's text: `content`, or Open WebUI 0.10's `output`.

    0.10 keeps the answer as a list of output items and may leave `content`
    empty (lab 2026-10-15: done=True, content '', the answer under output).
    Text items are joined; a tool call becomes a "[tool call] name args"
    line; tool results and reasoning are left out (the answer, not the data).
    """
    if not isinstance(m, dict):
        return ""
    content = m.get("content")
    if isinstance(content, str) and content.strip():
        return content
    out: List[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, list):
            for x in item:
                walk(x)
            return
        if isinstance(item, str):
            out.append(item)
            return
        if not isinstance(item, dict):
            return
        kind = str(item.get("type") or "")
        if kind in _SKIP_OUTPUT:
            return
        if "call" in kind and item.get("name"):
            out.append(f"[tool call] {item.get('name')} {item.get('arguments') or ''}".rstrip())
            return
        if isinstance(item.get("text"), str):
            out.append(item["text"])
            return
        for key in ("content", "output", "message"):
            if key in item:
                walk(item[key])
    walk(m.get("output"))
    return "\n".join(t for t in out if t and t.strip())


_TOOL_BLOCK = re.compile(r'<details type="tool_calls"(?P<attrs>[^>]*)>.*?</details>', re.S)
_ATTR = re.compile(r'(\w+)="([^"]*)"')


def compact_tool_calls(text: str) -> str:
    """One line per tool call instead of Open WebUI's block with the whole result.

    The result is the gateway's JSON, already readable in tool mode; what this
    mode adds is which tool the model called and with which arguments.
    """
    def one(match):
        attrs = dict(_ATTR.findall(match.group("attrs")))
        args = html.unescape(attrs.get("arguments", ""))
        return f"[tool call] {attrs.get('name', '?')} {args}".rstrip()
    return _TOOL_BLOCK.sub(one, text)


def parse_file(path: str) -> List[Tuple[str, str, str]]:
    rows = []
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 1:
                rows.append(("", parts[0], ""))
            else:
                rows.append((parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
    return rows


def shown(answer: Dict[str, Any], raw: bool) -> str:
    if raw:
        return json.dumps(answer, ensure_ascii=False, indent=2)
    lines = []
    for key in ("error", "routed", "handover"):
        if answer.get(key):
            lines.append(f"[{key}] {answer[key]}")
    text = answer.get("reply") or answer.get("suggested_reply") or answer.get("fallback_reply")
    lines.append(text if text else json.dumps(answer, ensure_ascii=False, indent=2)[:3000])
    # The model gets "next" appended by the gateway (X-BRCM-Raw is off for it); show it here too,
    # or a follow-up the answer offers is invisible in the test file.
    nxt = [q for q in answer.get("next") or [] if isinstance(q, str) and q.strip()]
    if text and nxt and "이어서 물어볼 만한 것" not in text:
        lines.append("\n이어서 물어볼 만한 것:\n" + "\n".join(f"- {q}" for q in nxt))
    return "\n".join(lines)


def tls_context(args) -> ssl.SSLContext:
    # A lab Open WebUI usually has a certificate from the lab's own CA.
    if args.insecure:
        return ssl._create_unverified_context()
    return ssl.create_default_context(cafile=args.ca_bundle or None)


CHAT_LOG = os.path.expanduser("~/.brcm-ask-chats")
_CHAT_LINE = re.compile(r"^chat: \S+/c/([0-9a-fA-F-]{36})\s*$")


def remember(chat_id: str) -> None:
    """Every chat a run makes, so --cleanup can find it after the run."""
    try:
        with open(CHAT_LOG, "a", encoding="utf-8") as handle:
            handle.write(chat_id + "\n")
    except OSError:
        pass


def forget(chat_ids: List[str]) -> None:
    if not chat_ids or not os.path.exists(CHAT_LOG):
        return
    with open(CHAT_LOG, encoding="utf-8") as handle:
        keep = [c.strip() for c in handle if c.strip() and c.strip() not in set(chat_ids)]
    with open(CHAT_LOG, "w", encoding="utf-8") as handle:
        handle.write("".join(c + "\n" for c in keep))


def cleanup(args) -> int:
    if not (args.webui and args.key):
        print("ask --cleanup needs --webui and --key")
        return 2
    if bad_key(args.key):
        print(f"ask: {BAD_KEY}")
        return 2
    ids: List[str] = []
    if args.cleanup:                    # result files: their "chat: ..." lines
        for pattern in args.cleanup:
            for path in sorted(glob.glob(pattern)) or [pattern]:
                try:
                    with open(path, encoding="utf-8") as handle:
                        ids += [m.group(1) for m in map(_CHAT_LINE.match, handle) if m]
                except OSError as exc:
                    print(f"skip {path}: {exc}")
    elif os.path.exists(CHAT_LOG):
        with open(CHAT_LOG, encoding="utf-8") as handle:
            ids = [c.strip() for c in handle if c.strip()]
    ids = list(dict.fromkeys(ids))
    webui = WebUI(args.webui, args.key, args.model, [], args.timeout, tls_context(args))
    gone = [c for c in ids if webui.delete(c)]
    forget(gone)
    # Only chats ask made are touched: ids come from its own log or result files.
    failed = ", ".join(f"{why} {n}" for why, n in webui.delete_failed.items())
    print(f"deleted {len(gone)}/{len(ids)} chat(s) made by ask"
          + ("" if len(gone) == len(ids) else f" (not deleted: {failed})" if failed
             else " (the rest were already gone or not yours)"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tool", nargs="?", help="tool name (tool mode), e.g. ops_query")
    parser.add_argument("question", nargs="?")
    parser.add_argument("--name", default="", help="the tool's name argument")
    parser.add_argument("-f", "--file", help="question file")
    parser.add_argument("-o", "--out", help="answer file (default ~/test/brcm-ask-<time>.txt; folder: BRCM_ASK_DIR)")
    parser.add_argument("--raw", action="store_true", help="print the whole tool result")
    parser.add_argument("--env", default="/etc/brcm-mcp/brcm-mcp.env")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--webui", help="Open WebUI base URL: ask the agent, one saved chat per question")
    parser.add_argument("--key", default=os.environ.get("BRCM_ASK_WEBUI_KEY", ""),
                        help="Open WebUI API key (Settings > Account); or BRCM_ASK_WEBUI_KEY, kept out of ps/history")
    parser.add_argument("--model", default="", help="the agent's model id in Open WebUI")
    parser.add_argument("--ca-bundle", default="", help="CA file for --webui (a lab CA)")
    parser.add_argument("--insecure", action="store_true", help="--webui without TLS verification (lab only)")
    parser.add_argument("--delete-every", type=int, default=0, metavar="N",
                        help="--webui: delete the chats this run made after every N answers (answers stay in the file)")
    parser.add_argument("--cleanup", nargs="*", metavar="RESULT_FILE",
                        help="--webui: delete the chats ask made, then exit; with result files, the chats"
                             " listed in them (chat: lines), else every chat recorded in ~/.brcm-ask-chats")
    parser.add_argument("--debug", action="store_true", help="--webui: show the start of each completion response")
    parser.add_argument("--tool-ids", default="", help="comma-separated; default: the model's own tools")
    parser.add_argument("--no-chips", action="store_true",
                        help="--webui: do not ask Open WebUI for the follow-up chips under each answer")
    args = parser.parse_args()

    if args.cleanup is not None:
        return cleanup(args)
    if args.file:
        questions = parse_file(args.file)
    elif args.webui and args.tool and not args.question:
        questions = [("", args.tool, args.name)]           # ask.py --webui URL ... "질문"
    elif args.tool and args.question:
        questions = [(args.tool, args.question, args.name)]
    else:
        parser.error("give a tool and a question, or -f FILE")
    if args.webui and not (args.key and args.model):
        parser.error("--webui needs --key and --model")
    if args.webui and bad_key(args.key):
        parser.error(BAD_KEY)

    # Not /tmp: results were hard to find among everything else there (admin,
    # 2026-10-15). BRCM_ASK_DIR picks another folder; -o names the file.
    out_dir = os.path.expanduser(os.environ.get("BRCM_ASK_DIR") or "~/test")
    out_path = args.out or os.path.join(out_dir, time.strftime("brcm-ask-%Y%m%d-%H%M%S.txt"))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    mcp: Optional[Mcp] = None
    webui: Optional[WebUI] = None
    if args.webui:
        webui = WebUI(args.webui, args.key, args.model, [], args.timeout, tls_context(args))
        webui.tool_ids = [t for t in args.tool_ids.split(",") if t] or webui.model_tools()
    else:
        mcp = Mcp(args.env, args.host, args.timeout)
        try:
            mcp.open()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"ask: cannot open an MCP session at {mcp.url} -- {exc}")
            return 1

    failed, made = 0, []
    with open(out_path, "w", encoding="utf-8") as out:
        def emit(text: str) -> None:
            print(text)
            out.write(text + "\n")
            out.flush()
        emit(f"# brcm-ask {time.strftime('%Y-%m-%d %H:%M:%S')} "
             f"{'webui ' + args.webui + ' model=' + args.model + ' tool_ids=' + ','.join(webui.tool_ids) if webui else 'tools ' + mcp.url}")
        if webui and not webui.tool_ids:
            # A model behind a connection (Private AI Services "PAIS: ..." agents) runs
            # its MCP tools on that side, so no Open WebUI tool ids is normal there.
            emit("# note: no Open WebUI tool_ids -- fine when the agent's tools run in Private AI Services;"
                 " a [tool call] line or real values in the first answer confirm it")
        chat_of_last = ""                        # the chat a ">" question continues
        for n, (tool, question, name) in enumerate(questions, 1):
            started = time.monotonic()
            follow = question.startswith(">")
            if follow:
                question = question[1:].strip()
            # A ">" line with no chat to continue (the first line, a failed question before it, a chat
            # --delete-every took) starts a new chat and says so (QA round 2 F4/F5).
            continued = bool(follow and webui and chat_of_last)
            tag = " (이어서)" if continued else (" (새 채팅 -- 이어갈 채팅 없음)" if follow and webui else "")
            label = f"[{n}/{len(questions)}] " + ("agent" if webui else tool) + tag
            emit(f"\n=== {label} ({'name=' + name if name else 'no name'})\nQ: {question}")
            try:
                if webui:
                    try:
                        text, link = webui.ask(question, continue_chat=chat_of_last if continued else "")
                    finally:
                        if webui.last_chat and webui.last_chat not in made:
                            made.append(webui.last_chat)
                            remember(webui.last_chat)
                        # A failed new chat leaves nothing to continue (QA round 2 F5).
                        chat_of_last = webui.last_chat
                    text = compact_tool_calls(text)
                    if text == "(empty answer)" or text.startswith("[error]"):
                        failed += 1
                    elif not args.no_chips and webui.last_chat and NEXT_TITLE not in text:
                        chips = webui.follow_ups(webui.last_chat, question, text)
                        if chips is not None:
                            # The UI's chips, under the heading the products use, so a reader of the file and
                            # lab159's judge see what the user is offered next.
                            text += f"\n\n{NEXT_TITLE}" + "".join(f"\n- {c}" for c in chips) + \
                                ("" if chips else " (칩 없음)")
                        else:
                            # Not under NEXT_TITLE: unread is not "none offered", and lab159 judges no chip on it.
                            text += f"\n\n{CHIPS_UNREAD}{webui.chips_unread or '이유 모름'})"
                    if args.debug or text == "(empty answer)":
                        emit(f"debug {webui.last_debug}")
                    emit(f"chat: {link}")
                else:
                    if not tool:
                        raise ValueError("no tool on this line (use 'tool | question')")
                    call_args = {"request": question}
                    if name:
                        call_args["name"] = name
                    answer = mcp.call(tool, call_args)
                    if answer.get("error"):
                        failed += 1
                    text = shown(answer, args.raw)
            except urllib.error.HTTPError as exc:
                text, failed = f"[error] HTTP {exc.code} {exc.reason}{moved(exc.code)}", failed + 1
            except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                # One odd answer must not end the run for the questions after it.
                text, failed = f"[error] {type(exc).__name__}: {exc}", failed + 1
            except http.client.HTTPException as exc:
                # A cut-off or garbled response is none of the above; its message is the server's bytes.
                text, failed = f"[error] {type(exc).__name__}: HTTP 응답 깨짐", failed + 1
            emit(f"A ({time.monotonic() - started:.1f}s, {len(text)} chars):\n{text}")
            if webui and args.delete_every and (len(made) >= args.delete_every or n == len(questions)):
                gone = [c for c in made if webui.delete(c)]
                forget(gone)
                emit(f"# deleted {len(gone)}/{len(made)} chat(s) of this run from Open WebUI")
                made = []
                chat_of_last = ""                # the next ">" cannot continue a chat that is gone
        emit(f"\n# {len(questions)} question(s), {failed} with an error. Saved to {out_path}")
    print(f"\nanswers saved: {out_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
