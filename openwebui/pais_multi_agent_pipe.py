"""
title: PAIS Multi-Agent Pipe (Authentik OAuth2 Password Grant)
author: open-webui / merged by AI Assistant
author_url: https://github.com/open-webui
version: 0.2.5
description: >
    VMware Private AI Services(PAIS)의 여러 Agent를 Open WebUI 모델 목록에
    동적으로 노출하고(1번 코드 방식), Authentik의 OAuth2 password grant로
    발급받은 토큰을 캐싱/자동 갱신하여 인증한다(2번 코드 방식).
    PAIS 3.0 built-in 인증(Authentik 없음)에서는 Valves 의 AUTH_MODE=api_token 으로
    PAIS 에서 발급한 API 토큰을 그대로 쓴다(0.2.0).
    0.2.1: 오류 문구·로그에서 토큰·비밀번호를 가림, 줄바꿈 등이 섞인 토큰은 요청 전에 막음,
    api_token 모드의 401 은 "토큰 만료·폐기" 로 말함, 모르는 AUTH_MODE 는 오류.
    0.2.2: 오류 본문의 일반 문장("bearer 토큰이 뭐야", "Bearer token is missing")은 가리지 않음 —
    "Bearer" 뒤가 한글 낱말이거나 정해 둔 영어 낱말일 때만, 그 밖의 값은 전처럼 모두 가림.
    상태 200 인 답 안에 온 오류(스트림의 오류 이벤트, 비스트림의 error 본문)를 버리지 않고 이유로 보임.
    앞 대화가 있으면 FORWARD_FALLBACK 의 max_tokens 를 그만큼 줄여 보냄(둘째 질문부터 빈 답이 나오던 것).
    0.2.3: 출처 줄("KB N · … /article/M")의 두 번호가 한두 자리 다르면 라벨을 링크(앞 답에 나온 번호)에 맞춤, 출력 한도에 잘린 답은
    끝에 그렇다고 적음, max_tokens 를 줄일 때 지금 질문의 길이도 셈.
    0.2.4: 출처 줄의 라벨에서 자리가 빠지거나 더해진 것(KB 44065 → 440685)도 두 자리 이내면 맞춤, 지금 질문이 "KB N" 으로 말한 번호도 아는 번호로 셈.
    도구가 MCP 서버에 연결하지 못해 답이 "All connection attempts failed" 뿐이면 값을 읽지 못했다는 문장으로 바꾸고, 짧은 답에 그 문구가
    섞였으면 아래에 그 뜻을 한 줄 적음(#1184).
    0.2.5: 앞 답의 표를 줄일 때 남기는 이름을 표마다 100자까지로 제한 — 앞에서부터 온전한 이름만, 나머지는 "외 N개"(첫 이름은 길어도 남김).
    긴 쿠버네티스 VM 이름이 둘 든 목록 뒤의 추이가 빈 답이던 것(#1154).
    client_id 와 password 는 코드에 두지 않는다 -- Open WebUI 의 Valves 에 넣는다.
    코드를 바꿔 저장하면 Valves 가 빈 기본값으로 돌아갈 수 있으니 그때마다 다시 확인한다.
requirements: httpx
"""

import json
import re
import time
import threading
from typing import Optional, Union, Generator, Iterator

import httpx
from pydantic import BaseModel, Field
from loguru import logger


class Pipe:
    class Valves(BaseModel):
        # --- PAIS API 설정 ---
        PAIS_API_BASE_URL: str = Field(
            default="https://<PAIS 주소>/api/v1/compatibility/openai/v1",
            description="PAIS OpenAI 호환 API Base URL (.../compatibility/openai/v1 까지).",
        )
        VERIFY_SSL: bool = Field(
            default=False,
            description="PAIS 및 Authentik 토큰 엔드포인트 SSL 검증 여부. 사내 CA 신뢰 전까지 False 권장.",
        )

        # --- 인증 방식 ---
        # PAIS 3.0 built-in(staticCredentials) 환경에는 Authentik 이 없다. 그때는 PAIS 로컬 계정으로
        # 발급한 API 토큰을 그대로 Bearer 로 쓴다. 기본값은 기존 동작(authentik) 그대로다.
        AUTH_MODE: str = Field(
            default="authentik",
            description="authentik = Authentik password grant(기존, 비우면 이것), api_token = PAIS 에서 발급한 API 토큰을 그대로 사용. 다른 값은 오류.",
        )
        PAIS_API_TOKEN: str = Field(
            default="",
            description="AUTH_MODE=api_token 일 때 쓰는 PAIS API 토큰. 코드에 두지 말고 Valves 에만 넣는다.",
        )

        # --- Authentik OAuth2 Password Grant 설정 ---
        # 3번 첨부에서 실제로 토큰 발급 및 /agents 조회까지 confirmed된 값을
        # 기본값으로 사용한다. 현재 환경은 "pais-backend"/"pais" 이원화 없이
        # 단일 "pais-provider"(Public 클라이언트, Application: pais) 구성이다.
        AUTHENTIK_TOKEN_URL: str = Field(
            default="https://<Authentik 주소>/application/o/token/",
            description="Authentik OAuth2/OIDC 토큰 엔드포인트.",
        )
        OIDC_CLIENT_ID: str = Field(
            default="",
            description=(
                "PAIS가 신뢰하는 Authentik provider(pais-provider, Public 클라이언트)의 Client ID."
            ),
        )
        OIDC_CLIENT_SECRET: str = Field(
            default="",
            description="Public 클라이언트이므로 비워둔다. 값이 있을 때만 요청에 포함한다.",
        )
        OIDC_USERNAME: str = Field(
            default="",
            description="Application의 필요 그룹(pais-users 등)에 소속된 Authentik 서비스 계정 사용자명.",
        )
        OIDC_PASSWORD: str = Field(
            default="",
            description="위 서비스 계정의 App Password/Token.",
        )
        OIDC_SCOPE: str = Field(
            default="openid groups profile email offline_access",
            description="3번에서 confirmed된 scope 조합.",
        )
        TOKEN_REFRESH_MARGIN_SECONDS: int = Field(
            default=60,
            description="토큰 실제 만료 시각보다 이 초만큼 앞서서 미리 갱신한다.",
        )

        # --- 동작 옵션 ---
        ENABLE_STREAMING: bool = Field(
            default=True, description="스트리밍 응답 사용 여부."
        )
        FORWARD_PARAMS: str = Field(
            default="max_tokens, temperature, top_p, frequency_penalty, presence_penalty, seed, stop",
            description=(
                "Open WebUI 의 Advanced Params 중 PAIS 로 넘길 키(쉼표로 구분). 비우면 수정 전처럼 아무것도 넘기지 않는다. "
                "기본값은 OpenAI 호환 API 가 공통으로 받는 것들이다. PAIS 가 모르는 키에 400 을 내면 그 호출만 "
                "파라미터 없이 한 번 다시 보내고 경고를 남기므로(FORWARD_RETRY), 여기에 더 넣어 보는 비용이 낮다. "
                "vLLM 전용 키(top_k, min_p, repetition_penalty)도 PAIS 가 받으면 넣을 수 있다."
            ),
        )
        FORWARD_DEFAULTS: str = Field(
            default="",
            description=(
                "밸브에서 고정할 값. \"max_tokens=4096, temperature=0.2\" 처럼 key=value 를 쉼표로 적는다. "
                "여기 적은 키는 Controls 에서 무엇을 보내든 이 값으로 나간다 -- 새 채팅마다 Controls 가 비어 있는 "
                "경로(API·ask --webui)와 사용자가 지우는 경우까지 덮으므로, 안전장치(예: max_tokens)는 여기 둔다. "
                "여기 없는 키는 Controls 값을 그대로 넘긴다(FORWARD_PARAMS 목록 안에서). 값에 쉼표가 드는 키(stop)는 "
                "Controls 로 보낸다."
            ),
        )
        FORWARD_FALLBACK: str = Field(
            default="max_tokens=8192",
            description=(
                "아무도 값을 안 준 키에 쓸 값. 우선순위는 FORWARD_DEFAULTS > Controls > 여기다 -- "
                "Controls 에서 일부러 낮춰 보는 것을 막지 않으면서, 새 채팅·API·ask --webui 처럼 "
                "Controls 가 비어 있는 경로에도 상한이 걸린다. 기본 8192 는 서버가 낼 수 있는 가장 긴 답 "
                "(KB 전문 VC_KB_FULL_CHARS=8000자)이 안 잘리는 값이다: 159 실측으로 토큰당 약 1.94자라 "
                "8192 토큰이 약 15,900자다. 앞 대화가 있거나 질문이 길면 max_tokens 는 그 길이만큼 자동으로 줄어든다"
                "(3072 까지, 여기 적은 값보다 커지지는 않음). 비우면 아무것도 안 건다."
            ),
        )
        FORWARD_RETRY: bool = Field(
            default=True,
            description=(
                "넘긴 파라미터 때문에 400 이 나면 그 호출만 파라미터 없이 한 번 다시 보낸다. "
                "끄면 400 이 그대로 사용자에게 보인다(어느 키가 문제인지 가릴 때)."
            ),
        )
        CONNECTION_TIMEOUT: float = Field(
            default=10.0, description="연결 타임아웃(초)."
        )
        READ_TIMEOUT: float = Field(
            default=300.0, description="응답 읽기 타임아웃(초)."
        )
        AGENTS_LIST_LIMIT: int = Field(
            default=400, description="/agents 조회 시 가져올 최대 개수."
        )

        # --- 대화 이력 처리 (KB 지어내기 방지) ---
        # The agent copied an earlier KB answer instead of calling a tool when
        # the full chat history (with that answer's text) was sent. Earlier
        # answers that carry KB text are therefore replaced by a stub, so the
        # only way to answer a new question is a new tool call.
        HISTORY_MODE: str = Field(
            default="strip_kb",
            description=(
                "full = 이력 그대로 / strip_kb = KB 가 든 이전 답은 짧은 표시로 바꿈(기본) / "
                "user_only = 이전 답을 모두 짧은 표시로 바꿈 / last_only = 마지막 질문만 보냄"
            ),
        )
        MAX_HISTORY_TURNS: int = Field(
            default=6,
            description="마지막 질문 앞에 남길 이전 대화 쌍의 최대 수 (0 = 이전 대화 없음).",
        )
        KEEP_ANSWER_CHARS: int = Field(
            default=600,
            description="strip_kb 에서 KB 가 아닌 이전 답을 남길 최대 글자 수.",
        )
        # An earlier TABLE was repeated as the answer to the same question, and once
        # rewritten into a table with datastores that do not exist (BRCM-MCP #57
        # section 3, 10-22 F2 Q4): no tool was called. strip_kb now also replaces
        # an earlier answer that holds a markdown table, so there is no table to copy.
        STRIP_TABLES: bool = Field(
            default=True,
            description="strip_kb 에서 마크다운 표(|---| 줄)가 든 이전 답도 짧은 표시로 바꿈.",
        )
        SAME_QUESTION_HINT: bool = Field(
            default=True,
            description="이전과 같은(거의 같은) 질문이면 '값이 바뀌었을 수 있으니 도구를 다시 호출' 한 줄을 붙임.",
        )
        # A fix question sent wrapped in backticks got no tool call and a made-up KB
        # answer ("근거 일치도: ★★★ 높음", no KB number, no link; 159 F1 10-23 01:00).
        TOOL_HINT: bool = Field(
            default=True,
            description="해결·방법 질문이나 영어 오류 문구가 든 질문에 '도구(KB 검색)로 답함' 한 줄을 붙임.",
        )
        # Two answers in one chat were tables no tool returned (159, 11-10 replay of an eleven-turn
        # chat, no CALL line in the gateway journal for either): "… 용량을 가장 많이 차지하고 있는
        # 개체는?" got 1,250/1,100/500/579 GB where vCenter says 932/916/898/684, and "DFW 룰
        # 확인해줘" got rules named sc-allow-all that NSX does not have. Both reused the header row
        # the earlier answer's table had left behind, and neither question carried any hint: one
        # names its own subject, the other holds a Latin word, so FOLLOWUP_HINT skipped both.
        STALE_DATA_HINT: bool = Field(
            default=True,
            description=(
                "앞 답의 표·차트·KB 를 줄여 보낸 채팅에서, 다른 힌트가 붙지 않은 질문에 "
                "'앞 답의 표와 수치는 남아 있지 않음 — 도구로 받은 것만 답함' 한 줄을 붙임."
            ),
        )
        KEEP_TABLE_HEADER: bool = Field(
            default=False,
            description="STRIP_TABLES 에서 앞 답 표의 머리 줄을 남김(11-10 이전 동작). 끄면 '(표 N행 생략 …)' 한 줄만 남음.",
        )
        FOLLOWUP_HINT: bool = Field(
            default=True,
            description="짧은 후속 질문('잠금 해제 방법' 등)에 앞 질문을 붙여 도구 호출을 유도.",
        )
        FOLLOWUP_MAX_CHARS: int = Field(
            default=25,
            description="이 글자 수 이하의 질문을 후속 질문으로 본다.",
        )
        # Open WebUI sends its own background tasks (chat title, follow-up chips, tags)
        # to the chat's model when no task model is set -- here that is the PAIS agent,
        # which then called tools for prompts nobody typed ("현재 발생 중인 주요 장애 …",
        # 159 10-23 00:51) and wrote chips unlike the answer's own list (BRCM-MCP #64).
        # The pipe answers those tasks itself, without PAIS.
        LOCAL_TASKS: bool = Field(
            default=True,
            description="Open WebUI 작업(제목·후속 질문 칩·태그 등)은 PAIS 를 부르지 않고 파이프가 직접 답함. 칩 = 마지막 답의 '이어서 물어볼 만한 것:' 줄 그대로.",
        )
        # The server's next questions are shown twice when chips are on: as the
        # "이어서 물어볼 만한 것:" list in the answer and as chips under it (159 10-24).
        # The pipe keeps the list out of the answer it hands Open WebUI and
        # remembers it per chat for the chips. The agent still writes the list.
        HIDE_NEXT_LIST: bool = Field(
            default=True,
            description="답 본문의 '이어서 물어볼 만한 것:' 목록은 숨기고 후속 질문 칩으로만 보임(LOCAL_TASKS 와 함께).",
        )
        FOLLOWUP_MAX_CHIPS: int = Field(
            default=5, description="후속 질문 칩 최대 개수."
        )
        FORCE_TOOL_CHOICE: bool = Field(
            default=False,
            description="(실험) payload 에 tool_choice=required 를 넣음. PAIS 가 받는지 쇼 뒤에 시험.",
        )

    def __init__(self):
        self.type = "manifold"
        self.id = "pais_multi_agent"
        self.name = "PAIS: "
        self.valves = self.Valves()
        self.assistants: list = []
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_lock = threading.Lock()
        # chat_id -> the "이어서 물어볼 만한 것:" lines last hidden from that chat's answer.
        self._next_lists: dict = {}
        # 요청마다 새 TCP/TLS 커넥션을 맺지 않도록, Pipe 인스턴스 생명주기 동안
        # 재사용하는 단일 httpx.Client. (Open WebUI <-> PAIS 구간 지연의 상당수는
        # 매 메시지마다 새 클라이언트를 생성/종료하며 발생하는 handshake 비용이었음)
        self._client_lock = threading.Lock()
        self._http_client: Optional[httpx.Client] = None

    def _get_http_client(self) -> httpx.Client:
        """토큰 발급/Agent 목록 조회/채팅 완료 호출에 공용으로 쓰는 persistent client.
        커넥션 풀을 유지해 매 요청마다 TLS 핸드셰이크가 반복되지 않도록 한다."""
        with self._client_lock:
            if self._http_client is None or self._http_client.is_closed:
                self._http_client = httpx.Client(
                    verify=self.valves.VERIFY_SSL,
                    timeout=httpx.Timeout(
                        connect=self.valves.CONNECTION_TIMEOUT,
                        read=self.valves.READ_TIMEOUT,
                        write=30.0,
                        pool=10.0,
                    ),
                    limits=httpx.Limits(
                        max_keepalive_connections=10,
                        max_connections=20,
                        keepalive_expiry=60.0,
                    ),
                )
            return self._http_client

    # ------------------------------------------------------------------
    # Authentik OAuth2 Password Grant (2번 코드 방식)
    # ------------------------------------------------------------------
    def _fetch_token(self) -> str:
        """Authentik에서 password grant로 새 access token을 발급받는다.
        client_id + username + password(+scope) 조합만 사용하며,
        Public 클라이언트이므로 client_secret은 값이 있을 때만 포함한다."""
        data = {
            "grant_type": "password",
            "client_id": self.valves.OIDC_CLIENT_ID,
            "username": self.valves.OIDC_USERNAME,
            "password": self.valves.OIDC_PASSWORD,
            "scope": self.valves.OIDC_SCOPE,
        }
        if self.valves.OIDC_CLIENT_SECRET:
            data["client_secret"] = self.valves.OIDC_CLIENT_SECRET

        client = self._get_http_client()
        resp = client.post(self.valves.AUTHENTIK_TOKEN_URL, data=data)

        if resp.status_code != 200:
            # An IdP may echo the submitted form back in its error body; the caller shows this text in the model list.
            body = self._safe(resp.text)[:500]
            logger.error(
                f"Authentik 토큰 발급 실패. Status: {resp.status_code}, Body: {body}"
            )
            raise RuntimeError(
                f"Authentik token request failed (HTTP {resp.status_code}): {body}"
            )

        payload = resp.json()
        access_token = payload.get("access_token")
        expires_in = payload.get("expires_in", 300)
        if not access_token:
            raise RuntimeError("Authentik 응답에 access_token이 없습니다.")

        self._access_token = access_token
        self._token_expires_at = time.time() + int(expires_in)
        logger.info(f"새 PAIS access token 발급 완료. 유효시간 {expires_in}s")
        return access_token

    def _get_access_token(self, force_refresh: bool = False) -> str:
        """캐시된 토큰을 반환하고, 없거나 만료 임박/강제 갱신 시 새로 발급한다."""
        mode = self._auth_mode()
        if mode is None:
            raise RuntimeError(self._unknown_mode_text())
        if mode == "api_token":
            # A static PAIS token cannot be refreshed here; a 401 means it was revoked or expired in PAIS.
            token = (self.valves.PAIS_API_TOKEN or "").strip()
            if not token:
                raise RuntimeError("AUTH_MODE=api_token 인데 PAIS_API_TOKEN 이 비어 있습니다.")
            # httpx rejects such a header and puts the whole "Bearer <token>" in its exception text, which
            # the model list and the log then show (QA #1143 F4). Stop before the request, naming no character.
            if not self._HEADER_SAFE.fullmatch(token):
                raise RuntimeError("PAIS_API_TOKEN 에 허용되지 않는 문자가 있습니다(줄바꿈 등).")
            return token
        with self._token_lock:
            now = time.time()
            margin = self.valves.TOKEN_REFRESH_MARGIN_SECONDS
            if (
                force_refresh
                or self._access_token is None
                or now >= (self._token_expires_at - margin)
            ):
                return self._fetch_token()
            return self._access_token

    # Spellings an admin types for each mode. Anything else is an error, not Authentik: a typo such as
    # "api-tokn" used to fall back to Authentik and fail on an unrelated grant error (QA #1143 F4).
    # Empty stays Authentik so a Valves record saved by 0.1.x keeps working.
    _AUTH_MODES = {
        "": "authentik", "authentik": "authentik", "oidc": "authentik",
        "api_token": "api_token", "api-token": "api_token", "apitoken": "api_token", "token": "api_token",
        "apikey": "api_token", "api_key": "api_token", "api-key": "api_token",
    }
    # Printable ASCII and inner spaces only: a pasted newline, tab, zero-width space or other non-ASCII
    # character cannot travel in an HTTP header.
    _HEADER_SAFE = re.compile(r"[\x20-\x7e]+")
    # "Bearer <value>" in any text we show or log; the value runs to a space or a quote, so the repr()
    # form httpx prints ("b'Bearer abc\\ndef'") is hidden whole. Whatever follows is hidden, short, cut or
    # odd as it may be, unless it is plainly a word of a sentence: Hangul to its end ("bearer 토큰이 뭐야")
    # or one of these English words ("Bearer token is missing"). A word hidden is the lesser harm.
    _CREDENTIAL = re.compile(
        r"(?i)\b(bearer)\s+"
        r"(?!(?:[가-힣]+|tokens?|is|was|not|must|auth|authentication|authorization|scheme|header|credentials?"
        r"|required|missing)[.:;?!)]*(?:[\s'\",}]|$))"
        r"[^\s'\",}]+")
    # A JWT with no "Bearer" in front ("token eyJ... expired"), whole or cut: "eyJ" is how base64 writes '{"'. To the
    # same end as above. The same letters stand inside names ("keyJson", "KeyJwt"), so: at the start of a word -- an
    # escape before it ("\\n", "\\x22", "%20") is no part of one -- and long, or with a dot; anywhere when its second
    # part is JSON too.
    _JWT = re.compile(r"(?:(?:(?<![A-Za-z0-9_])|(?<=\\[nrt])|(?<=\\x[0-9a-fA-F]{2})|(?<=\\u[0-9a-fA-F]{4})|(?<=%[0-9a-fA-F]{2}))"
                      r"eyJ(?=[A-Za-z0-9_-]{8}|[A-Za-z0-9_-]*\.)|eyJ(?=[A-Za-z0-9_-]*\.eyJ))[^\s'\",}]*")
    API_TOKEN_REJECTED = (
        "PAIS API 토큰이 만료되었거나 폐기되었습니다 — PAIS 에서 새 토큰을 발급해 "
        "PAIS_API_TOKEN 을 바꾸세요(만료 기본 720h)."
    )

    def _auth_mode(self) -> Optional[str]:
        """'authentik', 'api_token', or None for a value this pipe does not know."""
        return self._AUTH_MODES.get((self.valves.AUTH_MODE or "").strip().lower())

    def _uses_api_token(self) -> bool:
        return self._auth_mode() == "api_token"

    def _unknown_mode_text(self) -> str:
        raw = (self.valves.AUTH_MODE or "").strip()
        # A long value is most likely a token pasted into the wrong Valve; do not echo it.
        shown = f"'{raw}'" if len(raw) <= 20 and self._HEADER_SAFE.fullmatch(raw) else "(20자 넘는 값 — 토큰을 잘못 넣지 않았는지 확인)"
        return f"AUTH_MODE 값 {shown} 을 알 수 없습니다(authentik 또는 api_token)."

    def _auth_failure_label(self) -> str:
        mode = self._auth_mode()
        if mode == "api_token":
            return "PAIS API 토큰"
        if mode is None:
            return "인증 설정"
        return "Authentik 토큰 발급"

    def _safe(self, text) -> str:
        """Text for the chat, the model list or the log, with every credential this pipe knows hidden.

        One helper for every exception and error body: httpx quotes the Authorization header in its
        messages, and a server may echo it or the password-grant form back in an error body.
        Give it the whole text and cut the result: half a token at the end of a cut text is no longer one it knows."""
        text = str(text)
        secrets = [
            self.valves.PAIS_API_TOKEN, (self.valves.PAIS_API_TOKEN or "").strip(),
            self.valves.OIDC_PASSWORD, self.valves.OIDC_CLIENT_SECRET, self._access_token or "",
        ]
        # Longest first, so a stripped token does not leave the pasted spaces' neighbours behind.
        for value in sorted({s for s in secrets if s}, key=len, reverse=True):
            # Under 4 characters, hiding would blank ordinary words in every message.
            if len(value) < 4:
                continue
            for form in (value, repr(value)[1:-1], repr(value.encode("utf-8", "replace"))[2:-1]):
                text = text.replace(form, "***")
        return self._JWT.sub("***", self._CREDENTIAL.sub(lambda m: f"{m.group(1)} ***", text))

    ERROR_CHARS = 1000

    def _error_text(self, error) -> str:
        """The reason in an error PAIS or vLLM sent -- a string, {"message", "type", "code"}, or any other JSON -- on one
        line. Hidden first and cut after: cut first, half a token would no longer be the one _safe knows."""
        if isinstance(error, dict) and isinstance(error.get("message"), str) and error["message"].strip():
            kind = [str(error[k]) for k in ("type", "code") if error.get(k)]
            error = error["message"] + (f" ({', '.join(kind)})" if kind else "")
        elif not isinstance(error, str):
            error = json.dumps(error, ensure_ascii=False)
        text = " ".join(self._safe(error).split())
        return text if len(text) <= self.ERROR_CHARS else text[:self.ERROR_CHARS - 1] + "…"

    def _error_in(self, data, named: bool = False) -> str:
        """The error a JSON body or a stream event carries, "" when it carries none. `named`: the event said `event: error`,
        so whatever its data is, it is one."""
        if isinstance(data, dict):
            if data.get("error"):
                return self._error_text(data["error"])
            if data.get("object") == "error":
                return self._error_text(data)
        return self._error_text(data) if named and data else ""

    def _error_in_text(self, text: str) -> str:
        """The same of text that was no event: an error page, or a JSON error written over several lines."""
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        return self._error_in(data) or self._error_text(text)

    @staticmethod
    def error_line(error: str) -> str:
        """The error under an answer that had already begun."""
        return f"\n\n(PAIS 가 답하는 도중 오류를 보냈습니다: {error})"

    def _auth_headers(self, token: Optional[str] = None) -> dict:
        token = token or self._get_access_token()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # 다중 Agent 목록 조회 (1번 코드 방식)
    # ------------------------------------------------------------------
    def get_base_url(self) -> str:
        return self.valves.PAIS_API_BASE_URL

    def get_all_assistants(self) -> list:
        """PAIS의 /agents 엔드포인트에서 사용 가능한 모든 Agent 목록을 가져온다."""
        base_url = self.get_base_url()
        agents_url = f"{base_url}/agents?limit={self.valves.AGENTS_LIST_LIMIT}"

        try:
            headers = self._auth_headers()
        except Exception as e:
            logger.error(f"토큰 발급 중 오류: {self._safe(e)}")
            return [{"id": "error", "name": f"{self._auth_failure_label()} 실패: {self._safe(e)}"}]

        try:
            client = self._get_http_client()
            response = client.get(agents_url, headers=headers)

            if response.status_code == 200:
                return response.json().get("data", [])

            logger.error(
                f"Agent 목록 조회 실패. Status: {response.status_code}, "
                f"Body: {self._safe(response.text)[:500]}"
            )
            if self._uses_api_token():
                # The static token has no refresh: a 401 here is the token itself, and saying
                # "check the URL" sent people looking in the wrong place (QA #1143 F2).
                if response.status_code == 401:
                    return [{"id": "error", "name": self.API_TOKEN_REJECTED}]
                return [{"id": "error", "name": "PAIS에서 모델 목록을 가져오지 못했습니다. PAIS API 토큰/API Base URL을 확인하세요."}]
            # Authentik mode keeps the 0.1.x wording byte for byte (QA #1143 F1).
            return [
                {
                    "id": "error",
                    "name": "PAIS에서 모델 목록을 가져오지 못했습니다. OAuth 클라이언트/API Base URL을 확인하세요.",
                }
            ]
        except httpx.TimeoutException as e:
            logger.error(f"Agent 목록 조회 타임아웃: {self._safe(e)}")
            return [{"id": "error", "name": "PAIS 모델 목록 조회 타임아웃"}]
        except Exception as e:
            logger.error(f"Agent 목록 조회 오류: {self._safe(e)}")
            return [{"id": "error", "name": f"모델 목록 조회 오류: {self._safe(e)}"}]

    def get_assistant(self, assistant_id: str) -> Optional[dict]:
        for assistant in self.assistants:
            if assistant.get("id") == assistant_id:
                return assistant
        return None

    def pipes(self) -> list:
        """Open WebUI가 모델 선택 목록으로 사용할 Agent 목록을 반환한다."""
        self.assistants = self.get_all_assistants()
        return self.assistants

    # ------------------------------------------------------------------
    # 대화 이력 다듬기
    # ------------------------------------------------------------------
    # Short, declarative stubs: an imperative stub in brackets was echoed back
    # by the model as its own reply (10-22, Q4). The tool name tells the model
    # where "나머지 보여줘" goes without showing it any KB text to copy.
    _KB_STUB = "(KB 문서 답, {tool} 결과 — 본문 생략)"
    _ANSWER_STUB = "(이전 답 — 본문 생략)"
    _TABLE_ROWS = "(표 {n}행 생략 — 첫 열: {names}; 지금 값은 도구로 다시 조회)"
    _SAME_QUESTION = "(같은 질문: 값이 바뀌었을 수 있으니 도구를 다시 호출)"
    # The gateway's pie and gantt carry the table's numbers a second time ('"<vm>" : 932').
    _CHART = r"```mermaid\b.*?(?:```|\Z)"
    _CHART_STUB = "(차트 생략 — 지금 값은 도구로 다시 조회)"
    # Declarative like the other hints: it says what this chat holds, and the model draws the call.
    _STALE_HINT = (
        "(앞 답의 표와 수치는 이 대화에 남아 있지 않음: 값·목록·규칙은 이번에 도구를 호출해 받은 것만 답함. "
        "기억으로 표를 다시 만들지 않음)"
    )
    # Names no tool: an Operations alert name ("Datastore is running out of disk space 조치
    # 방법은?") is Operations' to answer, a log phrase the log tool's (3rd QA M4).
    _TOOL_HINT = (
        "(이 질문은 도구로 답함: 오류·해결은 KB 검색, 로그 줄은 로그 도구, 알림은 Operations. "
        "앞 답이나 기억으로 KB 를 쓰지 않음)"
    )
    # A fix or how-to question (close to the gateway's is_how_to/asks_kb_resolution). Not
    # "방법론" (methodology) and not a bare "어떻게" ("어떻게 지내", 3rd QA M4).
    _HOW_TO = (
        r"해결|조치|고치|방법(?!론)|절차|어떻게\s*(?:해|하|고치|고쳐|해결|조치|복구|설정|확인|바꾸|바꿔|풀)"
        r"|(?<![A-Za-z])how\s+(?:to|do\s+i|can\s+i|should\s+i)(?![A-Za-z])"
        r"|(?<![A-Za-z])(?:fix|resolve|resolution|workaround|troubleshoot)"
    )
    # An English error text: four or more Latin words in a row WITH an error word -- "how are you
    # doing today", "Nice to meet you all" are four Latin words too (3rd QA M4).
    _ENGLISH_RUN = r"[A-Za-z][A-Za-z'’-]*(?:\s+[A-Za-z][A-Za-z'’-]*){3,}"
    _ERROR_WORD = (
        r"(?<![A-Za-z])(?:error|errors|fail|fails|failed|failure|unable|cannot|can't|no\s+more|denied"
        r"|timeout|timed\s+out|not\s+responding|invalid|refused|not\s+found|unreachable|corrupt\w*"
        r"|mismatch|did\s+not|has\s+been\s+modified|out\s+of\s+\w+)(?![A-Za-z])"
    )
    # Looking for log lines is the log tool's question; a fix word still wins ("감사 로그에서
    # 로그인 실패 해결 방법"). "로그인" is a login, not a log.
    _LOG_SEARCH = r"줄|로그(?!인)|찾아|검색|들어간|(?<![A-Za-z])logs?(?![A-Za-z])"
    # Small talk, matched on the WHOLE message (3rd QA M5: "감사 로그" is an audit log, and a
    # question after "안녕하세요," is still a question).
    _GREETING = r"^\s*(?:안녕(?:하세요|하십니까|하신가요)?|hi|hello|hey|좋은\s*(?:아침|오후|저녁)(?:입니다|이에요)?)[\s,.!~]*"
    _CHIT_CHAT = (
        r"(?:감사(?:합니다|해요|해)?|고마워(?:요)?|고맙습니다|수고(?:하셨습니다|했어요|했어|하세요)?|잘했어(?:요)?"
        r"|넌\s*누구(?:야|니)?|너는\s*누구(?:야|니)?|누구(?:세요|야)|뭐\s*할\s*수\s*있어|무엇을\s*할\s*수\s*있나요"
        r"|어떻게\s*지내(?:요|세요)?|반가워(?:요)?|반갑습니다|좋아(?:요)?|네|응|알겠(?:어|습니다|어요)"
        r"|thanks?(?:\s+(?:a\s+lot|you))?|thank\s+you|ok(?:ay)?|good|great|how\s+are\s+you(?:\s+doing)?(?:\s+today)?"
        r"|nice\s+to\s+meet\s+you(?:\s+all)?|what\s+can\s+you\s+do(?:\s+for\s+me)?|who\s+are\s+you"
        r"|can\s+you\s+speak\s+\w+|도움말|help)[\s.!?~]*"
    )

    @classmethod
    def _needs_tool(cls, text: str) -> bool:
        """A fix/how-to question, or an English error text that is not a log-line search."""
        import re

        if re.search(cls._HOW_TO, text, re.I):
            return True
        return bool(re.search(cls._ENGLISH_RUN, text) and re.search(cls._ERROR_WORD, text, re.I)
                    and not re.search(cls._LOG_SEARCH, text, re.I))

    @classmethod
    def _drop_greeting(cls, text: str) -> str:
        import re

        return re.sub(cls._GREETING, "", text or "", flags=re.I).strip()

    @classmethod
    def _is_chit_chat(cls, text: str) -> bool:
        """A short greeting, thanks or "who are you", and nothing else."""
        import re

        t = (text or "").strip()
        if len(t) > 40:
            return False
        rest = cls._drop_greeting(t)
        # One or more small-talk pieces ("네 알겠습니다", "감사합니다, 수고하세요").
        return not rest or bool(re.fullmatch(rf"(?:{cls._CHIT_CHAT}[\s,]*)+", rest, re.I))
    # The whole message in one wrapper: ```…```, `…`, "…", '…', “…”, ‘…’, 「…」, 『…』.
    _WRAPPERS = (("```", "```"), ("`", "`"), ('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"),
                 ("「", "」"), ("『", "』"))
    # Only a wrapped QUESTION is unwrapped: a quoted phrase alone ('"Update virtual NIC"') is a log
    # phrase to look for, and the quotes say so (3rd QA L1).
    _ASKS = r"방법|해결|조치|알려|보여|찾아|뭐야|있어|\?|(?<![A-Za-z])(?:how|what|why|fix|show)(?![A-Za-z])"
    _FENCE_LANGS = ("bash", "sh", "shell", "zsh", "python", "py", "json", "yaml", "yml", "text", "txt",
                    "console", "powershell", "ps1", "log", "ini", "xml", "sql")

    @classmethod
    def _unwrap(cls, text: str) -> str:
        """The message without a wrapper around ALL of it. A quote inside a sentence ("… 'vmk1' 가
        들어간 줄") stays: only a message that starts and ends with one wrapper, holding no other
        copy of it, is unwrapped -- the model read the backticked sentence as a block to answer."""
        import re

        t = (text or "").strip()
        for left, right in cls._WRAPPERS:
            if len(t) > len(left) + len(right) and t.startswith(left) and t.endswith(right):
                inner = t[len(left):len(t) - len(right)]
                if left == "```" and "\n" in inner:
                    # A fence may name a language on its first line ("```text").
                    head, rest = inner.split("\n", 1)
                    if head.strip().lower() in cls._FENCE_LANGS + ("",) and rest.strip():
                        inner = rest
                if (left not in inner and right not in inner and inner.strip()
                        and re.search(cls._ASKS, inner, re.I)):
                    return inner.strip()
        return t
    def _unwrap_chip(self, bare: str) -> str:
        """A whole-message wrapper (_unwrap), then a chip's quotes and gloss (_bare_chip): the gloss
        is dropped only for a chip this pipe offered to the chat, or a quoted sentence with a gloss."""
        inner = self._unwrap(bare)
        if inner != bare:
            return inner
        if self._QUOTED_CHIP.match(bare):
            return self._bare_chip(bare)
        g = self._CHIP_GLOSS.match(bare)
        if g and any(bare.strip() == c for items in self._next_lists.values()
                     for c in (self._chip_text(self._ITEM.match(i).group(1)) for i in items if self._ITEM.match(i))):
            return g.group(1).strip()
        return bare

    # A typed question number, either case: "Q4 ...", "q1. ...".
    _QLABEL = r"^\s*[Qq]\d+[.):]?\s*"
    # "나머지 보여줘" and its variants; a sentence with more in it is a new question.
    # A sentence that is a document reference and nothing else (#1041), by its whole shape -- an allow-list. The first
    # rule here took any sentence holding "p.<n>" or "KB <n>" unless a listed word said it leaned on the chat, and the
    # words not on that list ("위 VM 들 중에 KB 318825 영향 받는 거 있어?", "KB 318825 말고 다른 방법 없어?", "KB 440685 관련 알림
    # 떠 있어?") lost their history and were told to open the KB (#1046 QA, 31 of 138 sentences). What is not one of
    # these shapes is shaped as before.
    #   the products' page chip      "<title> (p.4254) 보여줘", "show <title> (p.4254)" -- one digit too: notes are "(p.1)".
    #                                The title in Latin letters, as the manuals' are: a Korean one may be a sentence
    #                                ("앞 답이랑 비교해서 Configure Hosts (p.1234) 보여줘") and is taken only as an offered chip.
    #   a page by its citation       "VCF 9.1 문서 p.4241 요약해줘", "p. 529 보여줘", with a section's English heading
    #   a KB by its number           "KB 440685 요약해줘", "KB 440685 Cause 보여줘", "kb440685 나머지 보여줘", "summarize KB 440685"
    _DOC_SECTION = r"(?:\s+[A-Za-z][A-Za-z /]{0,40}?)?"
    _DOC_ASK = r"\s*(?:나머지\s*)?(?:요약|(?:요약해|보여|알려)\s*(?:줘|주세요))"
    _DOC_ONLY = (
        r"(?:[^\u3131-\u318E\uAC00-\uD7A3]+\(p\.\d+\)\s*보여\s*줘|show\s+[^\u3131-\u318E\uAC00-\uD7A3]+\(p\.\d+\)"
        r"|(?:[\w.]+(?:\s+[\w.]+){0,3}\s+문서\s+)?p\.\s?\d{2,}" + _DOC_SECTION + _DOC_ASK +
        r"|kb\s*#?\s*\d{5,}" + _DOC_SECTION + _DOC_ASK +
        r"|(?:show|summarize)\s+kb\s*#?\s*\d{5,}" + _DOC_SECTION + r")\s*[.!?]?"
    )
    # A chip this pipe offered that names a page or a KB is one too, whatever its shape (the chips are remembered).
    _DOC_NAMED = r"\(p\.\d+\)|(?<![\w.-])p\.\s?\d{2,}(?!\d)|(?<![a-z0-9])kb\s*#?\s*\d{5,}(?!\d)"
    # An answer out of the documents: its first line is the citation ("VCF 9.1 문서 p.4241 · …", "KB 434080 · …").
    _DOC_ANSWER = r"\bKB\s*\d{5,}|문서\s+p\.\s?\d+|knowledge\.broadcom\.com|근거\s*일치도"
    _PAGING = (
        r"(?:나머지|다음|더|계속|이어서)\s*(?:도|를|은|는)?\s*(?:페이지|거|것)?\s*(?:도|를)?\s*"
        r"(?:보여\s*줘|보여\s*주세요|보여\s*줄래|알려\s*줘|알려\s*주세요|줘|주세요|보기|해\s*줘)?[.!?]?"
        r"|more|next(?:\s*page)?|continue"
    )

    @classmethod
    def _same_text(cls, text: str) -> str:
        # Only form is ignored -- spacing, punctuation, case, a "Q4" label and a
        # polite ending ("보여줘" / "보여 주세요" / "보여요"). QA on 522e1cc: a 0.9
        # similarity marked "전원이 켜진 VM" after "전원이 꺼진 VM" as the same question.
        import re

        bare = re.sub(cls._QLABEL, "", text or "")
        bare = re.sub(r"[\s.,!?~·]+", "", bare).lower()
        return re.sub(r"(?:주세요|줘요|줘|요)$", "", bare)

    # Letters the kept names of one table may take. The count alone was limited: a top five with two Kubernetes VM names of some
    # sixty letters kept 146, and on 159 the trend asked after it came back empty six times of seven, while up to 117 it never
    # did in 46 (BRCM-MCP #1154). No valve: a new one can empty the saved ones when the code is replaced.
    _NAMES_CHARS = 100

    @classmethod
    def _names_kept(cls, firsts: list) -> str:
        """The first names whole, from the top, within _NAMES_CHARS; the rest as a count. Never a part of a name: the model
        would call a tool with it. The first one stays whatever its length -- "그 VM" is most often it. A name is said and counted
        once (a host's five NICs are five rows of one host), and a row with none in it is not counted."""
        every = list(dict.fromkeys(f for f in firsts if f))
        names = every[:8]
        kept, size = [], 0
        for name in names:
            size += len(name) + (2 if kept else 0)
            if kept and size > cls._NAMES_CHARS:
                break
            kept.append(name)
        if len(kept) < len(names):
            return ", ".join(kept) + f" 외 {len(every) - len(kept)}개"
        return ", ".join(kept) + (" …" if len(every) > 8 else "")

    @classmethod
    def _compact_tables(cls, text: str, table_mark, keep_header: bool = True) -> str:
        """Each markdown table becomes one line naming up to eight first-column values (_names_kept). QA on
        81b561b: replacing the whole answer lost what "그 호스트 로그 보여줘" points at; the values
        themselves stay out so there is nothing to copy. The header row went too on 11-10
        (keep_header=False from the valve): a nine-column DFW header left in view came back as a
        nine-column table of rules nobody had fetched."""
        lines = text.split("\n")
        out, i = [], 0
        while i < len(lines):
            # Leading pipes are optional in markdown ("a | b" over "---|---").
            if i + 1 < len(lines) and "|" in lines[i] and table_mark.match(lines[i + 1]):
                if keep_header:
                    out.append(lines[i])
                i += 2
                firsts = []
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    cells = lines[i].strip().strip("|").split("|")
                    firsts.append(cells[0].strip() if cells else "")
                    i += 1
                out.append(cls._TABLE_ROWS.format(n=len(firsts), names=cls._names_kept(firsts) or "-"))
                continue
            out.append(lines[i])
            i += 1
        return "\n".join(out)

    @staticmethod
    def _text_of(content) -> str:
        # Open WebUI sends either a string or a list of parts (text/image).
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(
                p["text"] for p in content if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
            )
        return ""

    def _forwarded_param_keys(self) -> list:
        """FORWARD_PARAMS 밸브가 고른 키들. 빈 값·공백은 버린다.

        Open WebUI 는 Advanced Params 를 요청 본문에 그대로 싣는데, 이 pipe 는 messages 와
        stream 만 PAIS 로 넘겼다. max_tokens 를 걸어도 효과가 없던 까닭이다(BRCM-MCP #271).
        PAIS 가 받는 키를 모르므로 밸브로 하나씩 늘린다.
        """
        raw = self.valves.FORWARD_PARAMS or ""
        seen, keys = set(), []
        for key in raw.replace("\n", ",").split(","):
            key = key.strip()
            if key and key not in seen and key not in ("model", "messages", "stream"):
                seen.add(key)
                keys.append(key)
        return keys

    _PAYLOAD_OWN = ("model", "messages", "stream")

    @staticmethod
    def _coerce(text: str):
        """\"4096\" -> 4096, \"0.2\" -> 0.2, \"true\" -> True; 나머지는 글자 그대로."""
        t = (text or "").strip()
        if re.fullmatch(r"-?\d+", t):
            return int(t)
        if re.fullmatch(r"-?\d*\.\d+", t):
            return float(t)
        if t.lower() in ("true", "false"):
            return t.lower() == "true"
        return t

    def _fixed_params(self, raw: str = None) -> dict:
        """FORWARD_DEFAULTS 가 고정한 값. 잘못 적은 조각은 조용히 버린다 -- 밸브 한 줄 때문에
        모든 질문이 죽는 것보다, 그 키가 안 나가는 편이 낫다(로그에는 남는다)."""
        fixed = {}
        text = self.valves.FORWARD_DEFAULTS if raw is None else raw
        for piece in (text or "").replace("\n", ",").split(","):
            if "=" not in piece:
                continue
            key, _, value = piece.partition("=")
            key = key.strip()
            if key and key not in self._PAYLOAD_OWN:
                fixed[key] = self._coerce(value)
        return fixed

    # What PAIS puts around the earlier turns and this pipe cannot count, the length of a first question that leaves the
    # value alone, and the least a table answer is left with.
    FALLBACK_MARGIN = 512
    FALLBACK_SHORT = 64
    FALLBACK_FLOOR = 3072

    @classmethod
    def _tokens(cls, content) -> int:
        """A message's tokens, estimated on the large side: one per non-ASCII character and per digit (addresses, UUIDs
        and timestamps are cut digit by digit), one per three other ASCII ones. The text parts only of a list."""
        used = 0
        for part in content if isinstance(content, list) else [content]:
            text = part.get("text") if isinstance(part, dict) else part
            if isinstance(text, str):
                plain = sum(c.isascii() and not c.isdigit() for c in text)
                used += len(text) - plain + -(-plain // 3)
        return used

    def _room_left(self, limit, messages: list, question=None):
        """FORWARD_FALLBACK's max_tokens, less what the earlier turns of `messages` (as sent to PAIS) and the user's
        `question` take. A first question within FALLBACK_SHORT keeps the value; a longer one gives up what is over it.

        159, 12-22: the second question of a chat got an empty answer five times out of five at 8192 and an answer at
        every value from 7700 down to 4096; a first question is answered at 8192. Presumably the instructions, tools,
        earlier turns, tool results and 8192 together pass the model's window of 17,408 tokens -- PAIS's own error was
        not seen. Read so, that second question's input was 9,217~9,708 tokens and a first one's is at most 9,216: a
        first question has as little as nothing to spare at 8192 (hence SHORT, not MARGIN), and a later one sent with
        this value stays 512 or more under the window for a tool result of the size seen there.
        The question is counted as the user wrote it: the hints this pipe adds went with those first questions too."""
        if type(limit) is not int or limit <= 0:
            return limit
        earlier = [m for m in messages or [] if m.get("role") != "system"]
        asked = next((i for i in range(len(earlier) - 1, -1, -1) if earlier[i].get("role") == "user"), None)
        if asked is not None:
            del earlier[asked]
        used = self._tokens(question) + sum(self._tokens(m.get("content")) for m in earlier)
        room = limit - self.FALLBACK_MARGIN - used if earlier else min(limit, limit + self.FALLBACK_SHORT - used)
        return max(min(self.FALLBACK_FLOOR, limit), room)

    def forwarded_values(self, body: dict, messages: list = None) -> dict:
        """이 호출이 PAIS 로 보낼 샘플링 파라미터.

        FORWARD_DEFAULTS(고정) > Controls > FORWARD_FALLBACK(아무도 안 줬을 때) 순이다.

        고정값이 Controls 를 이기는 것은 새 채팅마다 Controls 가 비어 있는 경로(API, ask --webui)와
        사용자가 지운 경우까지 덮어야 안전장치가 안전장치이기 때문이다. 폴백은 그 아래에 둔다 --
        max_tokens 8192 는 안전장치가 아니라 "정상 답이 안 잘리는 값"(KB 전문 8,000자)이라,
        Controls 에서 일부러 낮춰 보는 것을 막으면 안 된다.
        FORWARD_DEFAULTS (forced) > Controls > FORWARD_FALLBACK (when nobody gave one).
        Only the fallback's max_tokens gives way to the earlier turns in `messages` (_room_left): the other two are
        somebody's own number.
        """
        fixed = self._fixed_params()
        fallback = self._fixed_params(self.valves.FORWARD_FALLBACK)
        keys = list(self._forwarded_param_keys())
        for key in list(fixed) + list(fallback):   # 적어 둔 키는 목록에 없어도 보낸다(적은 사람이 뜻한 것)
            if key not in keys:
                keys.append(key)
        question = next((m.get("content") for m in reversed((body or {}).get("messages") or [])
                         if isinstance(m, dict) and m.get("role") == "user"), None)
        out = {}
        for key in keys:
            if key in fixed:
                out[key] = fixed[key]
            elif (body or {}).get(key) is not None:
                out[key] = body[key]
            elif key in fallback:
                out[key] = self._room_left(fallback[key], messages, question) if key == "max_tokens" else fallback[key]
        return out

    def _offered(self, bare: str) -> bool:
        """Whether the sentence is, word for word, a chip this pipe offered to some chat (HIDE_NEXT_LIST keeps them)."""
        return any(bare.strip() == self._chip_text(found.group(1))
                   for items in self._next_lists.values() for found in map(self._ITEM.match, items) if found)

    # The product by its name, not by its subjects: "NSX", "NSX-T", "NSX에서" -- not inside a name ("nsx-edge-vm01").
    _NSX_NAMED = r"(?<![A-Za-z0-9_-])NSX(?:-T)?(?![A-Za-z0-9_-])"

    def _doc_call(self, earlier: list) -> str:
        """Whom the call line of a document reference names (#1041). A chip is pressed under the answer that offered
        it, so the tool is that answer's: NSX's when the citation line of the answer, or the question it answered, names
        NSX -- walking back over chips, as the second chip of "원인 -> 해결" follows the first chip. The citation line and
        not the text: a VCF page names NSX Manager among the services it starts, and the whole text sent the issue's own
        chip to nsx_query. Four rounds of telling the product by the subjects of the question (BGP, T0, 엣지, 세그먼트 ...)
        were wrong both ways -- "bgp-test-vm 디스크 통합 방법" is vCenter's, "TEP 터널 다운 원인" NSX's (#1046 QA) -- so no
        list of subjects here. An NSX document whose question and title both leave the product out goes to vcenter_query,
        which says it does not hold it; that is the gateway's to mend, which knows the product that answered last.
        With no document answer just before, both tools are named and the model picks from the sentence, as it did."""
        import re

        answers = [i for i, m in enumerate(earlier) if m.get("role") == "assistant"]
        if not answers or not re.search(self._DOC_ANSWER, self._text_of(earlier[answers[-1]].get("content"))):
            return "vcenter_query(NSX 문서면 nsx_query)"
        for i in reversed(answers):
            text = self._text_of(earlier[i].get("content")).strip()
            asked = next((self._text_of(m.get("content")) for m in reversed(earlier[:i]) if m.get("role") == "user"), "")
            asked = re.sub(self._QLABEL, "", asked).strip()
            if re.search(self._NSX_NAMED, (text.splitlines() or [""])[0] + "\n" + asked, re.I):
                return "nsx_query"
            if not re.fullmatch(self._DOC_ONLY, asked, re.I):
                break
        return "vcenter_query"

    def _shape_history(self, messages: list) -> list:
        """Trim what earlier turns the agent sees, so it calls a tool for every
        new question instead of rewriting an earlier KB answer from memory."""
        import re

        mode = (self.valves.HISTORY_MODE or "strip_kb").strip().lower()
        if mode == "full" or not messages:
            return messages

        system = [m for m in messages if m.get("role") == "system"]
        turns = [m for m in messages if m.get("role") in ("user", "assistant")]
        last_user = None
        for i in range(len(turns) - 1, -1, -1):
            if turns[i].get("role") == "user":
                last_user = i
                break
        if last_user is None:
            return messages
        if mode == "last_only":
            return system + [turns[last_user]]

        earlier = turns[:last_user]
        # Keep only the last N user/assistant pairs before the current question.
        keep = max(0, int(self.valves.MAX_HISTORY_TURNS)) * 2
        earlier = earlier[-keep:] if keep else []

        kb_mark = re.compile(r"\bKB\s*\d{5,}|knowledge\.broadcom\.com|근거\s*일치도")
        # A markdown table's separator row: "|---|---|", "| :--- | ---: |".
        table_mark = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*\|", re.M)
        shaped = []
        # True once an earlier answer went out without its data: from then on the model holds
        # the question and the names but none of the values.
        data_left_out = False
        for m in earlier:
            if m.get("role") != "assistant":
                shaped.append(m)
                continue
            text = self._text_of(m.get("content"))
            if mode == "user_only" or kb_mark.search(text):
                if kb_mark.search(text):
                    tool = "nsx_query" if re.search(r"\bNSX\b", text) else "vcenter_query"
                    stub = self._KB_STUB.format(tool=tool)
                    data_left_out = True
                else:
                    stub = self._ANSWER_STUB
                shaped.append({"role": "assistant", "content": stub})
            else:
                if self.valves.STRIP_TABLES and re.search(self._CHART, text, re.S):
                    # Before the tables: a chart block has no "|---|" row and its numbers
                    # were still in view after the table beside it had gone.
                    text = re.sub(self._CHART, self._CHART_STUB, text, flags=re.S)
                    data_left_out = True
                if self.valves.STRIP_TABLES and table_mark.search(text):
                    # Declarative, like the KB stub: values in an old table are stale
                    # by the next question, and a table in view was copied or extended.
                    text = self._compact_tables(text, table_mark, bool(self.valves.KEEP_TABLE_HEADER))
                    data_left_out = True
                limit = max(0, int(self.valves.KEEP_ANSWER_CHARS))
                cut = text if len(text) <= limit else text[:limit] + " …(생략)"
                shaped.append({"role": "assistant", "content": cut})
        current = turns[last_user]
        # "나머지 보여줘" with no earlier text to copy made the model write a
        # paragraph about `more` values instead of calling the tool (10-22).
        # Spell out the call it should make; the server keeps the page.
        cur_text = self._text_of(current.get("content")).strip()
        bare = re.sub(self._QLABEL, "", cur_text)
        unwrapped = self._unwrap_chip(bare)
        if unwrapped != bare:
            cur_text = cur_text[: len(cur_text) - len(bare)] + unwrapped
            bare = unwrapped
            current = {"role": "user", "content": cur_text}
        plain = current
        is_paging = bool(re.fullmatch(self._PAGING, bare, re.I))
        # A document page or a KB named by its number and nothing else ("Start VCF Management Services (p.4254) 보여줘",
        # "VCF 9.1 문서 p.4241 요약해줘", "KB 440685 Cause 보여줘") -- most often a chip pressed under a document answer --
        # was answered in the same chat with no tool call and a start-up order the document does not hold (159 12-11,
        # run 48784198813 rows 21·22, #1041; main too). The page is the server's to open: the turn goes alone with a line
        # to call once with the sentence as it is, as "나머지 보여줘" does. No valve, for the reason given below.
        # Not a turn with an attachment: the turn is rebuilt as text and a screenshot would be lost.
        attached = isinstance(current.get("content"), list) and any(
            isinstance(p, dict) and p.get("type") not in (None, "text") for p in current.get("content"))
        doc_only = bool(re.fullmatch(self._DOC_ONLY, bare.strip(), re.I)
                        or (re.search(self._DOC_NAMED, bare, re.I) and self._offered(bare)))
        if doc_only and not is_paging and not attached:
            # The answer just before, of the whole history: MAX_HISTORY_TURNS may be 0.
            tool = self._doc_call(turns[:last_user])
            hint = (f"문서 쪽·KB 를 가리킨 질문: {tool} 를 request 에 이 문장 그대로 넣어 한 번 호출하고 그 결과만 옮김 -- "
                    "쪽·KB 의 내용·절차는 결과에 있는 것만, 앞 답이나 기억으로 쓰지 않음(앞 답은 이 대화에 없음)")
            return system + [{"role": "user", "content": f"{cur_text}\n({hint})"}]
        if is_paging:
            prev_tool = None
            for m in reversed(shaped):
                if m.get("role") == "assistant":
                    hit = re.search(r"(vcenter_query|nsx_query|ops_query|logs_query)", m.get("content", ""))
                    prev_tool = hit.group(1) if hit else None
                    break
            # "나머지 보여줘" after a few stripped answers was answered with no tool call, in the shape of those answers: a
            # head line, "(표 31행 생략 — 첫 열: …; 지금 값은 도구로 다시 조회)" with counts the model made up, and no CALL in
            # the gateway journal (159 BRCM-MCP #728, 11-18: three of three after a gantt in a ten-question chat, while
            # the same flow in a fresh chat called the tool every time) -- an earlier stripped turn in view is an example
            # of answering one without a tool. The gateway, not the model, keeps which list goes on (Turn.last_product
            # and the products' paging), so the turn goes alone. No valve on purpose: a new valve can empty the saved
            # ones when the code is replaced (README, 10-22); HISTORY_MODE=full gives the whole chat as before.
            # "그 결과만 답함" alone was read as "sum it up": 159 11-18 the rest's gantt block and head line were dropped and a sentence of
            # the model's own ("vCenter에서 발생한 …" for Operations alerts) took their place. Say what to keep.
            hint = (f"{prev_tool or '앞 답을 낸 도구(모르면 vcenter_query)'} 를 request=\"나머지 보여줘\" 로 한 번 호출하고 "
                    "그 답을 고치지 않고 그대로 옮김(첫 줄, ``` 차트 블록, 표, 끝 줄 모두) -- 앞 답은 이 대화에 없음, "
                    "어느 목록을 이을지는 서버가 앎")
            return system + [{"role": "user", "content": f"{cur_text}\n({hint})"}]
        elif (
            self.valves.FOLLOWUP_HINT
            and len(bare) <= int(self.valves.FOLLOWUP_MAX_CHARS)
            # A greeting is not a follow-up: the line asked for a tool call (159, 10-23).
            and not self._is_chit_chat(bare)
            # A sentence that names its own subject (a product, an object, a
            # Latin term) is a new question, not a follow-up.
            and not re.search(
                r"[A-Za-z]{2,}|호스트|데이터스토어|클러스터|스냅샷|라이선스|인증서|네트워크|알림|알람|로그|스위치|세그먼트",
                bare,
            )
        ):
            # A short follow-up ("잠금 해제 방법") was answered from the model's
            # own knowledge with no tool call (10-22, F3). Naming the earlier
            # question lets it build a full request, and the line asks for a
            # call; the earlier question carries the subject the tool needs.
            prev_q = None
            for m in reversed(shaped):
                if m.get("role") == "user":
                    prev_q = re.sub(self._QLABEL, "", self._text_of(m.get("content"))).strip()
                    break
            if prev_q:
                prev_q = prev_q[:120]
                current = {
                    "role": "user",
                    # The first wording made the model resend the earlier
                    # question verbatim as the tool request (10-22, F3 Q2:
                    # "해결방법" became a second log search). Ask for the new
                    # words plus the earlier subject instead.
                    "content": (
                        f"{cur_text}\n(앞 질문 '{prev_q}' 의 주제에 대한 '{bare}'. "
                        f"도구가 필요하면 request 에 '{bare}' 를 꼭 넣고 앞 질문의 주제 낱말을 붙임 -- "
                        f"앞 질문 문장을 그대로 다시 보내지 않음)"
                    ),
                }
        if self.valves.SAME_QUESTION_HINT and not is_paging:
            # The same sentence again in one chat was answered by repeating the
            # earlier answer with no tool call (BRCM-MCP #57 section 3, 10-22
            # 14:18). Every earlier question counts, also the ones MAX_HISTORY_TURNS
            # dropped: the model may still have answered it from what it kept.
            # Only when the earlier answer came from a tool: a repeated greeting needs no
            # tool call, and the hint made the model call one (2nd QA M-B).
            tool_answer = re.compile(
                r"vcenter_query|nsx_query|ops_query|ops_top_n|ops_get_metric|logs_query|logs_incident"
                r"|logs_correlate|본문 생략|행 생략"
            )
            now = self._same_text(bare)
            for j, m in enumerate(turns[:last_user]):
                if m.get("role") != "user":
                    continue
                reply = turns[j + 1] if j + 1 < last_user else {}
                reply_text = self._text_of(reply.get("content")) if reply.get("role") == "assistant" else ""
                from_tool = bool(
                    table_mark.search(reply_text) or kb_mark.search(reply_text) or tool_answer.search(reply_text)
                )
                if (
                    len(now) >= 4
                    and from_tool
                    and not self._is_chit_chat(bare)
                    and self._same_text(self._text_of(m.get("content"))) == now
                ):
                    current = {
                        "role": "user",
                        "content": f"{self._text_of(current.get('content'))}\n{self._SAME_QUESTION}",
                    }
                    break
        if (
            self.valves.TOOL_HINT
            and not is_paging
            # One hint per message: the follow-up and same-question lines already ask for a call.
            and current is plain
            and not self._is_chit_chat(bare)
            and self._needs_tool(self._drop_greeting(bare))
        ):
            current = {"role": "user", "content": f"{cur_text}\n{self._TOOL_HINT}"}
        if (
            self.valves.STALE_DATA_HINT
            and data_left_out
            and not is_paging
            # One hint per message, and the last in line: the others name the call to make.
            and current is plain
            and not self._is_chit_chat(bare)
        ):
            current = {"role": "user", "content": f"{cur_text}\n{self._STALE_HINT}"}
        return system + shaped + [current]

    # ------------------------------------------------------------------
    # Chat Completion 호출
    # ------------------------------------------------------------------
    # ---- Open WebUI background tasks (BRCM-MCP #64) ----
    NEXT_TITLE = "이어서 물어볼 만한 것:"
    MORE = "나머지 보여줘"
    # "이어서 보려면 '나머지 보여줘'" / "나머지 44건은 '나머지 보여줘' 로" in any quote style,
    # but not "나머지 0개는 …" (a real misprint, vcenter tools.py 2026-10-16).
    _Q = r"['\"‘’“”`]?"
    # "나머지 1건을 보려면 "나머지 보여줘"라고 말씀해 주세요" (159 11-02 13:31): the model's own wording
    # of the paging hint, "라고/이라고" instead of the server's "로".
    _MORE_LINE = re.compile(r"이어서\s*보려면\s*" + _Q + r"나머지\s*보여\s*줘" + _Q
                            + r"|나머지(?!\s*0\s*[개건대줄명곳])\s*[^\n]{0,30}?" + _Q + r"나머지\s*보여\s*줘" + _Q + r"\s*(?:로|이?라고)")
    _END_LINE = re.compile(r"문서의\s*끝입니다")
    # Heading variants seen from models: bold, "###", no colon, full-width colon.
    # The server's heading, and the model's rewordings of it ("이어서 다음과 같이 질문하실 수 있습니다:",
    # "이어서 물어볼 수 있는 질문:", 159 11-02 03:55): anything that starts with 이어서 and ends with a colon.
    # English (BRCM-MCP #874, 12-01): asked in English, the model translated the heading to "Follow-up questions:"
    # although the instructions say to keep it, and the chips stayed in the answer as a plain list.
    _HEAD = re.compile(r"^\s*(?:#+\s*)?\**\s*(?:(이어서\s*물어볼\s*만한\s*것|관련)\s*\**\s*[:：]?|(이어서[^|:：'\"]{0,30})\s*\**\s*[:：]"
                       r"|((?i:suggested\s+follow[- ]?ups?|follow[- ]?up\s+questions?|suggested\s+questions?|you\s+(?:can|could|may)\s+also\s+ask))\s*\**\s*[:：]?)\s*\**\s*$")
    _ITEM = re.compile(r"^(?:[-*•]|\d+[.)])\s+(.*)$")
    # The model's own offer list under another heading ("추가로 확인이 필요한 사항이 있다면 말씀해
    # 주세요:") with each item a quoted question and a gloss: '"다음 변화점 보여줘" (남은 변화점 확인)'
    # (159, an Operations 3-month onset chat, 2026-10-30). The quoted sentence is the chip; the gloss is not.
    # Backticks too: on 11-02 the model wrote "* `sc-nfs01-ds 왜 문제야?` (스토리지 이슈 원인 분석)", which
    # Open WebUI showed as copyable code and no chips.
    _QUOTED_ITEM = re.compile(r"^(?:[-*•]|\d+[.)])\s+\**\s*[\"“‘'`]([^\"”’'`]{2,80})[\"”’'`]\**\s*([(（][^)）]*[)）])?\s*\.?\s*$")
    # A chip keeps the model's gloss ("sc-nfs01-ds 왜 문제야? (스토리지 이슈 원인 분석)", admin 11-02) and the
    # pipe takes it off again when the chip comes back as the next question (_unwrap), so the server
    # sees the bare sentence -- the quoted form sent as typed went to a log search (159 11-02 12:57).
    _CHIP_GLOSS = re.compile(r"^(.*?\S)\s+([(（][^)）]*[)）])$")
    _QUOTED_CHIP = re.compile(r"^[\"“‘'`]([^\"”’'`]{2,80})[\"”’'`]\s*(?:[(（][^)）]*[)）])?\s*\.?$")
    # The model's own offer heading before a run of quoted items: short, ends with ":" or "?", and names
    # questions or next steps. Held until the next line says whether a quoted list follows.
    _OFFER_HEAD = re.compile(r"^\s*(?:#+\s*)?\**\s*[^|]{2,60}?(?:질문|도와드릴|다음\s*단계|이어서|추천|확인|문의|물어|궁금)[^|]{0,30}?[:：?？]\s*\**\s*$")

    @classmethod
    def _chip_text(cls, item: str) -> str:
        """The chip for one list item: a quoted question keeps its gloss, the quotes go."""
        q = (item or "").strip()
        q = re.sub(r"^\*\*(.*)\*\*$", r"\1", q).strip()
        m = cls._QUOTED_CHIP.match(q)
        if m:
            inner = m.group(1).strip()
            g = cls._CHIP_GLOSS.match(q.rstrip("."))
            gloss = g.group(2) if g else ""
            return f"{inner} {gloss}".strip() if gloss else inner
        return q.strip("`").strip()

    @classmethod
    def _bare_chip(cls, text: str) -> str:
        """The question a chip stands for: quotes and the trailing gloss removed. Only a whole message
        that is a quoted sentence, or a sentence plus one gloss the pipe itself attached, is touched."""
        t = (text or "").strip()
        m = cls._QUOTED_CHIP.match(t)
        if m:
            return m.group(1).strip()
        return t

    @staticmethod
    def _task_of(__task__, __metadata__) -> str:
        task = __task__ or (__metadata__ or {}).get("task") or ""
        return str(task).split(".")[-1].lower()

    @classmethod
    def _output_text(cls, item) -> str:
        """Text of Open WebUI 0.10+ `output` items: an answer can be saved there with
        `content` left empty (lab 2026-10-15; 159 chats read back empty 10-24)."""
        if isinstance(item, str):
            return item
        if isinstance(item, list):
            return "\n".join(t for t in (cls._output_text(x) for x in item) if t and t.strip())
        if not isinstance(item, dict):
            return ""
        kind = str(item.get("type") or "")
        if kind in ("function_call_output", "tool_result", "tool_call_output", "reasoning", "web_search_call") \
                or "call" in kind:
            return ""
        if isinstance(item.get("text"), str):
            return item["text"]
        for key in ("content", "output", "message"):
            if key in item:
                return cls._output_text(item[key])
        return ""

    @classmethod
    def _last_answer(cls, messages: list) -> str:
        for m in reversed(messages or []):
            if isinstance(m, dict) and m.get("role") == "assistant":
                text = cls._text_of(m.get("content"))
                if not text.strip():
                    text = cls._output_text(m.get("output"))
                if text.strip():
                    return text
        return ""

    @classmethod
    def _history_answer(cls, prompt: str) -> str:
        """The last ASSISTANT turn inside the task prompt's <chat_history>, for an
        Open WebUI that does not pass the chat itself in the task body."""
        m = re.search(r"<chat_history>(.*?)</chat_history>", prompt or "", re.S)
        hist = m.group(1) if m else (prompt or "")
        parts = re.split(r"(?im)^\s*(USER|ASSISTANT)\s*:", hist)
        last = ""
        for i in range(1, len(parts) - 1, 2):
            if parts[i].upper() == "ASSISTANT":
                last = parts[i + 1]
        return last

    @classmethod
    def follow_up_chips(cls, answer: str, limit: int = 5) -> list:
        """Chips are the answer's own list, copied: a chip is sent back word for word,
        so only sentences the server offered route and page correctly (#64)."""
        lines = (answer or "").splitlines()
        lists, listed = {}, set()
        for i, line in enumerate(lines):
            h = cls._HEAD.match(line)
            if not h:
                continue
            # An English heading is the model's translation of 이어서 물어볼 만한 것 (#876 review P2-1). The
            # server's own Korean list still wins when both are there: only its sentences route (#64, review P3-A).
            key = "next_en" if h.group(3) else "next" if (h.group(1) or h.group(2) or "").startswith("이어서") else "related"
            got = []
            for j in range(i + 1, len(lines)):
                raw = lines[j]
                t = raw.strip()
                if not t:
                    if got:
                        break
                    continue
                it = cls._ITEM.match(t)
                if not it:
                    break
                listed.add(j)
                if raw[:1] in (" ", "\t") and len(raw) - len(raw.lstrip()) >= 2 and got:
                    continue  # a sub-item belongs to the line above, not a question of its own
                q = cls._chip_text(it.group(1))
                # A KB title with its Broadcom link is a reference, not a question to send back.
                if q and "://" not in q and q not in got:
                    got.append(q)
            if got or key not in lists:     # an empty list (links only) must not keep a later one out
                lists[key] = lists.get(key) or got
        chips = lists.get("next") or lists.get("next_en") or []
        # The model sometimes put the offers under "관련:" instead (159 10-23, 1022-final
        # instructions), with the "이어서" list empty or gone; take them from there then.
        if not chips:
            chips = lists.get("related") or []
        if not chips:
            chips = cls._quoted_offers(lines, listed)
        # "문서의 끝입니다." anywhere outside the lists: a finished document has no "more".
        rest = "\n".join(l for k, l in enumerate(lines) if k not in listed)

        def bare(c: str) -> str:            # "나머지 보여줘 (설명)" is the paging chip too
            g = cls._CHIP_GLOSS.match(c)
            return g.group(1).strip() if g else c

        if cls._END_LINE.search(rest):
            chips = [c for c in chips if bare(c) != cls.MORE]
        elif cls._MORE_LINE.search(rest) and (not chips or bare(chips[0]) != cls.MORE):
            chips = [cls.MORE] + [c for c in chips if bare(c) != cls.MORE]
        return chips[: max(0, limit)]

    @classmethod
    def _quoted_offers(cls, lines: list, listed: set) -> list:
        """The last run of quoted-question items in the answer, whatever heading the model gave it;
        a line of plain text in between ends the run, so an earlier table or list is not read."""
        got = []
        for raw in reversed(lines):
            t = raw.strip()
            if not t:
                if got:
                    break
                continue
            it = cls._QUOTED_ITEM.match(t)
            if it:
                q = it.group(1).strip()
                if it.group(2):
                    q = f"{q} {it.group(2)}"
                if q and "://" not in q and q not in got:
                    got.insert(0, q)
                continue
            if got:
                break
            if cls._ITEM.match(t):
                continue        # a trailing unquoted item (a gloss line) above the quoted ones
            break
        return got

    @classmethod
    def chat_title(cls, messages: list) -> str:
        for m in messages or []:
            if isinstance(m, dict) and m.get("role") == "user":
                t = " ".join(cls._text_of(m.get("content")).split())
                t = cls._unwrap(t) if t else t
                if t:
                    return t if len(t) <= 40 else t[:39].rstrip() + "…"
        return ""

    class _NextListFilter:
        """Drops the "이어서 물어볼 만한 것:" heading and its "- " lines from streamed
        text, line by line, and keeps the lines it dropped (HIDE_NEXT_LIST)."""

        def __init__(self, head_re, item_re, offer_head_re=None, quoted_re=None):
            self.head_re, self.item_re = head_re, item_re
            self.offer_head_re, self.quoted_re = offer_head_re, quoted_re
            self.pending, self.state, self.items, self.held = "", "text", [], ""
            # The model's own offer list ("다음 단계로 무엇을 도와드릴까요?" + quoted items, 11-02): held
            # from its heading on, dropped at the end of the answer when quoted items followed, shown
            # again as soon as ordinary text follows instead. Only at the END of the answer: an earlier
            # list the text goes on after is not the offers.
            self.offer_held, self.offer_items = "", []

        def _line(self, line: str) -> str:
            bare = line.rstrip("\r")
            if self.state == "text":
                h = self.head_re.match(bare)
                if h and (h.group(3) or (h.group(1) or h.group(2) or "").startswith("이어서")):
                    self.state, self.held = "list", ""
                    return ""
                if self.offer_head_re is not None and self.offer_head_re.match(bare):
                    self.state, self.offer_held, self.offer_items = "offer", line + "\n", []
                    return ""
                return line + "\n"
            if self.state == "offer":
                t = bare.strip()
                if not t:
                    self.offer_held += line + "\n"
                    return ""
                if self.quoted_re is not None and self.quoted_re.match(t):
                    self.offer_items.append(t)
                    self.offer_held += line + "\n"
                    return ""
                # A plain "- 질문" item under a heading that names questions ("다음 단계로 무엇을
                # 도와드릴까요?", "추천 질문:") is an offer too (159 11-02 13:31: no quotes, no chips).
                if (self.item_re.match(t) and re.search(r"질문|도와드릴|추천", self.offer_held.split("\n", 1)[0])
                        and (self.offer_items or not re.search(r"[|]", t))):
                    self.offer_items.append(t)
                    self.offer_held += line + "\n"
                    return ""
                # Ordinary text after the heading: not the offers, show what was held.
                self.state = "text"
                out, self.offer_held, self.offer_items = self.offer_held + line + "\n", "", []
                return out
            # in the list: blank lines before or between items are held, items are dropped
            t = bare.strip()
            if not t:
                self.held += line + "\n"
                if self.items:
                    self.state = "text"
                    out, self.held = self.held, ""
                    return out
                return ""
            it = self.item_re.match(t)
            if it:
                self.items.append(t)
                self.held = ""
                return ""
            self.state = "text"
            out, self.held = self.held + line + "\n", ""
            return out

        def feed(self, chunk: str) -> str:
            self.pending += chunk
            out = []
            while "\n" in self.pending:
                line, self.pending = self.pending.split("\n", 1)
                out.append(self._line(line))
            return "".join(out)

        def flush(self, cut: bool = False) -> str:
            """The end of the answer. `cut`: it stopped in mid-line at the output limit -- half a question is no chip."""
            rest, self.pending = self.pending, ""
            if cut and self.state == "list" and re.match(r"[-*•\d]", rest.strip()):
                rest = ""
            out = self._line(rest) if rest else ""
            if self.state == "offer":
                if self.offer_items:
                    # The answer ended on the model's offer list: it becomes the chips (as "- " items).
                    self.items = self.items or [f"- {t.lstrip('-*• ').lstrip('0123456789.) ')}" for t in self.offer_items]
                    self.state, self.offer_held = "text", ""
                else:
                    out, self.offer_held = out + self.offer_held, ""
            return out.rstrip("\n")

    _KB_SAID = re.compile(r"\bKB\s*#?\s*(\d{5,7})(?!\d)|/article/(\d{5,7})(?!\d)", re.I)

    @classmethod
    def _kb_known(cls, messages: list) -> set:
        """The KB numbers this chat has been answered with, as "KB N" or a link: in the earlier answers, of the whole
        history, not of what _shape_history leaves of it. And those the question now asked names the same way: the first
        answer to "KB 440685 보여줘" has no earlier one to go by (159, 12-23). Not a bare number, which may be a port, nor
        an earlier question's, which may be a typo the answer has since put right."""
        known, messages = set(), [m for m in messages or [] if isinstance(m, dict)]
        asked = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        for m in messages:
            if m.get("role") not in ("assistant", "tool") and m is not asked:
                continue
            text = cls._text_of(m.get("content")) or (cls._output_text(m.get("output")) if m.get("output") else "")
            known.update(a or b for a, b in cls._KB_SAID.findall(text))
        return known

    class _CitationFixer:
        """Mends the number of a citation line the model miscopied: "KB 440658 · Resolution (이어서) · https://…/article/440685"
        for the tool's 440685, four times of four on 159 (#1157). Only the label, never the link: "KB 440685 · vSAN … /article/
        326000" is a new document under the last one's label, and the link is what the reader opens. And only where it is a
        slip of the pen: the link is a number of an earlier answer or of this question, the label is not, and at most two digits
        were changed, left out, added or swapped with the next ("KB 44065" for 440685, 159 12-23).

        A line is held only while it may still be a citation -- to its end when it begins with "KB <number>", a character
        or two otherwise."""

        _START = re.compile(r"[\s>*_#•\-\[(]*(?:(?:출처|Source)\**\s*[:：]\s*[*_\[]*)?KB\s*\d", re.I)
        _MAY_START = re.compile(r"[\s>*_#•\-\[(]*(?:(?:출(?:처)?|S(?:o(?:u(?:r(?:ce?)?)?)?)?)?|(?:출처|Source)\**\s*[:：]?\s*[*_\[]*)(?:K(?:B\s*)?)?", re.I)
        # The label may be two digits shorter or longer than an article's number; the link is the number itself. The "·" stands right
        # behind the label, as the tools write it: "KB 44065 은 다른 문서입니다 · …" says something of KB 44065.
        _LINE = re.compile(r"([^\n]*?\bKB\s*)(\d{3,9})(?!\d)([\s*_)\]]*·[^\n]*?/article/)(\d{5,7})(?!\d)([^\n]*)", re.I)
        # A sentence about two documents ("KB 440658 · 폐기됨, 대신 …/article/440685 참고"): the label is what it says it is.
        _TWO = re.compile(r"대신|폐기|대체|참고")
        HOLD = 400

        def __init__(self, known: set):
            self.known, self.held, self.passing = known, "", False

        @staticmethod
        def _one_slip(n: str) -> set:
            """`n` and what one slip makes of it: a digit left out, added or changed, or two neighbours swapped."""
            cuts = [(n[:i], n[i:]) for i in range(len(n) + 1)]
            return ({n} | {a + b[1:] for a, b in cuts if b} | {a + b[1] + b[0] + b[2:] for a, b in cuts if len(b) > 1}
                    | {a + d + b[k:] for a, b in cuts for d in "0123456789" for k in (0, 1)})

        def _mend(self, line: str) -> str:
            m = self._LINE.fullmatch(line)
            if not m or not self._START.match(line) or self._TWO.search(line) or re.search(r"\bKB\s*\d{5,}|/article/", m.group(3)[:-9] + m.group(5), re.I):
                return line
            said, linked = m.group(2), m.group(4)
            if (said == linked or linked not in self.known or said in self.known
                    or not self._one_slip(said) & self._one_slip(linked)):       # two slips apart at most: they meet half way
                return line
            logger.warning(f"pais pipe: citation line said KB {said} and linked {linked}; the label is made the link's")
            return m.group(1) + linked + m.group(3) + linked + m.group(5)

        def feed(self, chunk: str) -> str:
            out = []
            for piece in re.findall(r"[^\n]*\n|[^\n]+", chunk):
                ends = piece.endswith("\n")
                if self.passing:
                    out.append(piece)
                    self.passing = not ends
                    continue
                self.held += piece
                if ends:
                    out.append(self._mend(self.held[:-1]) + "\n")
                    self.held = ""
                elif len(self.held) > self.HOLD or not (self._START.match(self.held) or self._MAY_START.fullmatch(self.held)):
                    out.append(self.held)
                    self.held, self.passing = "", True
            return "".join(out)

        def flush(self) -> str:
            line, self.held = self.held, ""
            return self._mend(line)

    def _hiding(self, meta: dict) -> Optional[str]:
        """The chat id to remember a hidden list under, or None when lists stay."""
        if not (self.valves.HIDE_NEXT_LIST and self.valves.LOCAL_TASKS):
            return None
        return str((meta or {}).get("chat_id") or "") or None

    def _remember(self, chat_id: str, items: list) -> None:
        if items:
            self._next_lists[chat_id] = items
        else:
            self._next_lists.pop(chat_id, None)
        while len(self._next_lists) > 500:  # bounded: oldest chats first
            self._next_lists.pop(next(iter(self._next_lists)))

    def strip_next_list(self, text: str, chat_id: Optional[str], cut: bool = False) -> str:
        if not chat_id or not text:
            return text
        f = self._NextListFilter(self._HEAD, self._ITEM, self._OFFER_HEAD, self._QUOTED_ITEM)
        out = f.feed(text) + f.flush(cut)
        self._remember(chat_id, f.items)
        return out.rstrip() + ("\n" if text.endswith("\n") else "")

    def local_task(self, task: str, body: dict, __metadata__: dict = None) -> Optional[str]:
        """The JSON Open WebUI expects for its task, or None when the task is not ours."""
        if not task:
            return None
        import json

        meta = __metadata__ or {}
        tbody = meta.get("task_body") or body.get("metadata", {}).get("task_body") or {}
        chat = tbody.get("messages") if isinstance(tbody, dict) else None
        prompt = self._text_of((body["messages"][-1] or {}).get("content")) if body.get("messages") else ""
        if task in ("follow_up_generation", "follow_ups_generation"):
            answer = self._last_answer(chat) if chat else self._history_answer(prompt)
            cid = str(meta.get("chat_id") or (tbody.get("chat_id") if isinstance(tbody, dict) else "") or "")
            hidden = self._next_lists.get(cid) if cid else None
            if hidden and not any(self._HEAD.match(l) for l in answer.splitlines()):
                answer = answer.rstrip() + "\n\n" + self.NEXT_TITLE + "\n" + "\n".join(hidden)
            return json.dumps({"follow_ups": self.follow_up_chips(answer, self.valves.FOLLOWUP_MAX_CHIPS)},
                              ensure_ascii=False)
        if task == "title_generation":
            return json.dumps({"title": self.chat_title(chat or [])}, ensure_ascii=False)
        if task == "tags_generation":
            return json.dumps({"tags": []})
        if task == "query_generation":
            # Web search skips an empty list; the user's own question is the best query.
            last_q = ""
            for m in reversed(chat or []):
                if isinstance(m, dict) and m.get("role") == "user":
                    last_q = " ".join(self._text_of(m.get("content")).split())
                    break
            return json.dumps({"queries": [last_q] if last_q else []}, ensure_ascii=False)
        if task == "emoji_generation":
            return ""
        if task == "autocomplete_generation":
            return json.dumps({"text": ""})
        if task:
            # Any other Open WebUI task: still nothing for the agent to do with tools.
            return "{}"
        return None

    def pipe(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __metadata__: dict = None,
        __event_emitter__=None,
        __task__=None,
        __task_body__=None,
    ) -> Union[str, Generator, Iterator]:
        if self.valves.LOCAL_TASKS:
            meta = dict(__metadata__ or {})
            if __task_body__ and not meta.get("task_body"):
                meta["task_body"] = __task_body__
            task = self._task_of(__task__, meta)
            done = self.local_task(task, body, meta)
            if done is not None:
                logger.info(f"pais pipe: Open WebUI task {task} answered locally ({len(done)} chars)")
                return done
        target_id = body["model"][body["model"].find(".") + 1 :]
        target_assistant = self.get_assistant(target_id)

        if not target_assistant:
            # pipes()가 아직 호출되지 않았거나 캐시가 비어있는 경우 한 번 더 시도
            self.assistants = self.get_all_assistants()
            target_assistant = self.get_assistant(target_id)

        if not target_assistant:
            # Outside Authentik mode a list that failed is a token or AUTH_MODE problem the admin must fix;
            # "Agent not found" hid it (QA #1143 F2). Authentik mode keeps its 0.1.x reply.
            if self._auth_mode() != "authentik" and len(self.assistants) == 1 and self.assistants[0].get("id") == "error":
                return f"Error: {self.assistants[0].get('name')}"
            return "Error: 요청한 Agent를 찾을 수 없습니다."

        try:
            token = self._get_access_token()
        except Exception as e:
            logger.error(f"토큰 발급 중 오류: {self._safe(e)}")
            return f"Error: {self._auth_failure_label()} 실패: {self._safe(e)}"

        base_url = self.get_base_url()
        url = f"{base_url}/agents/{target_assistant['id']}/chat/completions"

        # 주의(2번 코드에서 확인된 사항): payload에 "model" 필드를 넣으면
        # PAIS가 400 UNEXPECTED_MODEL 오류를 반환하므로 의도적으로 생략한다.
        payload = {
            "messages": self._shape_history([m for m in body.get("messages") or [] if isinstance(m, dict)]),
            "stream": body.get("stream", self.valves.ENABLE_STREAMING),
        }
        # Open WebUI 의 Advanced Params 를 PAIS 로 넘긴다. 2026-11-04: 모델이 머리줄 한 문장을
        # 587회 반복해 78초 동안 21,800자를 쏟고 연결이 끊겼는데(BRCM-MCP #271), Controls 에서
        # max_tokens=2048 을 걸어도 아무 일도 일어나지 않았다 -- 여기서 두 키만 담아 보내느라
        # 그 값이 버려지고 있었다. 위 model 주석이 보이듯 PAIS 는 모르는 키에 400 을 내므로,
        # 밸브로 키를 하나씩 늘리고 400 이 나면 뺀다. 기본값은 max_tokens 하나다.
        sampling = self.forwarded_values(body, payload["messages"])
        payload.update(sampling)
        forwarded = list(sampling)
        if forwarded:
            logger.info(f"pais pipe: forwarding {sampling} to PAIS")
        if self.valves.FORCE_TOOL_CHOICE:
            payload["tool_choice"] = "required"

        client = self._get_http_client()

        def do_request(bearer_token: str):
            headers = self._auth_headers(bearer_token)
            req = client.build_request("POST", url, headers=headers, json=payload)
            resp = client.send(req, stream=payload["stream"])
            return resp

        try:
            response = do_request(token)

            # 토큰이 만료/거부된 경우 한 번 강제 갱신 후 재시도 (커넥션은 그대로 재사용)
            if response.status_code == 401 and self._uses_api_token():
                # No refresh exists for a PAIS API token, so a retry would only send the same rejected token.
                response.close()
                logger.warning("pais pipe: PAIS rejected the API token (401)")
                return f"Error: {self.API_TOKEN_REJECTED}"
            if response.status_code == 401:
                response.close()
                token = self._get_access_token(force_refresh=True)
                response = do_request(token)

            # PAIS 가 모르는 파라미터에 400 을 낸다(위 model 주석). 어느 키를 받는지 미리 알 수 없으므로
            # 그 호출만 파라미터를 빼고 한 번 다시 보내고, 어느 키였는지 로그에 남긴다 -- 밸브에 키를
            # 더해 보는 값이 싸진다. 답은 나가되 그 파라미터는 안 먹은 것이므로 경고로 남긴다.
            if response.status_code == 400 and forwarded and self.valves.FORWARD_RETRY:
                body_text = response.read().decode("utf-8", errors="ignore")
                response.close()
                logger.warning(
                    f"pais pipe: PAIS 400 with forwarded params {forwarded} -- retrying without them. "
                    f"body={self._safe(body_text)[:300]}"
                )
                for key in forwarded:
                    payload.pop(key, None)
                forwarded = []
                response = do_request(token)

            if response.status_code != 200:
                body_text = response.read().decode("utf-8", errors="ignore")
                response.close()
                return f"Error: PAIS 응답 오류 (Status {response.status_code}): {self._safe(body_text)[:1000]}"

            hide = self._hiding(__metadata__)
            known = self._kb_known(body.get("messages"))
            watch = self._ConnectionWatch(body.get("messages"), self._text_of)
            if payload["stream"]:
                return self.stream_generator(response, __event_emitter__, hide, known, watch)
            else:
                try:
                    data = response.json()
                    error = self._error_in(data)
                except ValueError:
                    if not response.text.strip():
                        raise
                    data, error = {}, self._error_in_text(response.text)
                response.close()
                if error:
                    logger.error(f"pais pipe: PAIS sent an error in a 200 answer: {error}")
                choice = (data.get("choices") or [{}])[0]
                text = (choice.get("message") or {}).get("content") or ""
                if not text.strip():
                    message = choice.get("message") or {}
                    said = [k for k in ("reasoning_content", "reasoning") if message.get(k) is not None]
                    thought = sum(len(message.get(k) or "") for k in said) if said else None
                    logger.warning(f"pais pipe: empty answer (finish_reason={choice.get('finish_reason')}, "
                                   f"reasoning {'not sent' if thought is None else f'{thought} chars'})")
                    return self.empty_answer(choice.get("finish_reason"), thought, error)
                cut = choice.get("finish_reason") == "length"
                shown = self.strip_next_list(text, hide, cut)
                listed = len(shown.rstrip()) < len(text.rstrip())
                if known:
                    fixer = self._CitationFixer(known)
                    shown = fixer.feed(shown) + fixer.flush()
                shown = watch.feed(shown) + watch.finish()
                if cut and not listed:
                    shown += self.CUT_LINE
                return shown + (self.error_line(error) if error else "")

        except httpx.TimeoutException as e:
            return (
                f"Error: {self.valves.READ_TIMEOUT}초 후 요청이 시간 초과되었습니다. "
                f"READ_TIMEOUT을 늘리거나 요청을 단순화해보세요. ({self._safe(e)})"
            )
        except httpx.ConnectError as e:
            return f"Error: PAIS에 연결할 수 없습니다. PAIS_API_BASE_URL과 네트워크 상태를 확인하세요. ({self._safe(e)})"
        except Exception as e:
            logger.error(f"예상치 못한 오류: {self._safe(e)}")
            return f"Error: 예상치 못한 오류가 발생했습니다: {self._safe(e)}"

    # Under an answer the output limit cut off: it looked finished. Not when the hidden list of next questions had
    # begun -- the answer above it is whole.
    CUT_LINE = "\n\n(출력 한도에 닿아 잘렸습니다 — 범위를 좁혀 다시 물어보세요.)"

    @staticmethod
    def empty_answer(finish: Optional[str], thought: Optional[int] = None, error: str = "") -> str:
        """What the chat shows when PAIS ended the answer without a word of visible text. `error` is the reason PAIS gave.
        `thought` is None when no reasoning field ever came: 0 would read as "it did not think"."""
        seen = "생각 글자 수는 받지 못함" if thought is None else f"생각 {thought}자"
        why = (f"모델이 답을 쓰기 전에 출력 한도(max_tokens)에 닿았습니다({seen})" if finish == "length"
               else f"모델이 보이는 글 없이 답을 끝냈습니다(finish_reason={finish or '없음'}, {seen})")
        if error:
            why = f"PAIS 가 오류를 보냈습니다: {error.rstrip('.')}"
        # Leading blank lines: whitespace the model did send must not turn this into a code block.
        return (f"\n\n답을 받지 못했습니다 -- {why}. 도구가 읽은 값은 있었을 수 있지만 화면에 옮겨지지 않았습니다. "
                "같은 질문을 다시 보내거나, 대상을 하나로 좁혀 다시 물어보세요.")

    class _ConnectionWatch:
        """The words a tool call ends with when the MCP server is not there (httpx's, for a minute of every redeploy), written
        up by the model as an answer: `esx09 에 "All connection attempts failed" 경보가 발생했습니다`, or alone (#1184, 159 12-23).

        PAIS runs the tools itself and what it sends back, as far as this pipe has ever read it, is the answer's text: which
        calls were made and how they ended is not seen here, so "every call failed" cannot be asked. Told from the text alone:
        - the words and nothing else: FAILED is shown in their place -- but not when the question is about a log, an error or
          a message, or the chat has spoken of the words before: "로그에서 가장 많이 나온 오류 메시지 한 줄만", "그 문구만 다시 적어줘"
          are rightly answered with them (#1184 QA P2). There they stay, with NOTE under them;
        - the words inside a short answer that carries no data: it may be true (a log's commonest message), so it is left as
          it is, with NOTE under it, which holds either way -- and without it to such a question or in such a chat.
        Anything longer, with a table, a time, a count the question did not give, a log line, or to a question about the words,
        a log or an error, is not touched. Text is held only while all of it so far is the beginning of those words."""

        WORDS = "all connection attempts failed"
        FAILED = "MCP 서버에 연결하지 못해 값을 읽지 못했습니다(0건이라는 뜻이 아닙니다). 잠시 뒤 다시 물어 주세요."
        NOTE = ("\n\n(\"All connection attempts failed\" 는 도구가 서버에 연결하지 못했을 때도 나오는 문구입니다 — 그런 경우라면 값을 읽지 못한 "
                "것이고 0건이라는 뜻이 아닙니다. 잠시 뒤 다시 물어 주세요.)")
        SHORT = 400
        _AROUND = " \t\r\n\"'`*“”‘’()[]>-.!。"
        _ABOUT = re.compile(r"로그|(?<![a-z])logs?(?![a-z])|오류|에러|error|메시지|문구|이벤트|event|실패|연결|connect|원인|의미|무슨|뭐야|(?<![가-힣])뜻", re.I)
        _DATA = re.compile(r"^\s*\|.*\||```|~~~|\bKB\s*\d|://|조회한 결과|\d{1,2}:\d\d|\d{4}-\d\d", re.M)
        # None at all is no data: "현재 경보는 0건입니다. (All connection attempts failed)" is the failure written up as a zero.
        _COUNT = re.compile(r"(?<![\d.,])(?!0\s*(?:건|개|대|회|번))\d[\d.,]*\s*(?:건|개|대|회|번|%)")
        # The model, or the server for a product it cannot reach ("ConnectError: …"), has said that it was not read.
        _SAID = re.compile(r"연결(?:을|이)?\s*(?:하지|되지|할|될|안)|(?:읽|가져오|불러오|조회하)지(?:는|를)?\s*못|connect\s*error|login failed", re.I)

        def __init__(self, messages: list, text_of):
            said = [(m.get("role"), text_of(m.get("content"))) for m in messages or [] if isinstance(m, dict)]
            last = next((i for i in range(len(said) - 1, -1, -1) if said[i][0] == "user"), None)
            self.question = said.pop(last)[1] if last is not None else ""
            self.off = self.WORDS in self._flat(self.question)
            # An earlier answer that was the words alone, or that had NOTE put under it, is the same failure and not talk of it:
            # in the minute the server is away one question follows another in one chat (#1184 QA G-1).
            self.about = bool(self._ABOUT.search(self.question)) or any(
                self.WORDS in self._flat(text) and not (role == "assistant" and (self.NOTE.strip() in text or self._alone(text)))
                for role, text in said if role in ("user", "assistant"))
            self.held, self.passing, self.seen = "", self.off, ""

        @staticmethod
        def _flat(text: str) -> str:
            return " ".join(text.lower().split())

        @classmethod
        def _alone(cls, text: str) -> bool:
            return cls._flat(text.strip(cls._AROUND)) == cls.WORDS

        def feed(self, text: str) -> str:
            if len(self.seen) <= self.SHORT:
                self.seen += text
            if self.passing or not (self.held or text.strip()):     # leading blank lines go out as they come
                return text
            self.held += text
            so_far = self._flat(self.held.lstrip(self._AROUND))
            if self.WORDS.startswith(so_far) or so_far.rstrip(self._AROUND) == self.WORDS:
                return ""
            out, self.held, self.passing = self.held, "", True
            return out

        def finish(self) -> str:
            """What is still to be shown at the end of the answer."""
            rest, self.held = self.held, ""
            if self._alone(rest):
                logger.warning("pais pipe: the answer was only the tool's connection failure")
                return rest + self.NOTE if self.about else self.FAILED
            seen = self.seen
            if (self.off or self.about or len(seen) > self.SHORT or self.WORDS not in self._flat(seen)
                    or self._DATA.search(seen) or self._SAID.search(seen)):
                return rest
            given = re.sub(r"\s", "", self.question)
            if any(re.sub(r"\s", "", n) not in given for n in self._COUNT.findall(seen)):
                return rest
            logger.warning("pais pipe: a tool's connection failure is in the answer's text")
            return rest + self.NOTE

    def stream_generator(self, response, __event_emitter__=None, hide: Optional[str] = None, known: Optional[set] = None, watch=None):
        """SSE(data: {...}) 스트림을 파싱해서 delta content만 순차적으로 yield한다.
        공용 persistent client는 여기서 닫지 않고 response만 닫아 커넥션(keep-alive)을
        다음 요청에서도 재사용할 수 있게 한다."""
        filt = self._NextListFilter(self._HEAD, self._ITEM, self._OFFER_HEAD, self._QUOTED_ITEM) if hide else None
        cite = self._CitationFixer(known) if known else None  # after the filter: only what will be seen
        watch = watch or self._ConnectionWatch([], self._text_of)      # last: what the reader is about to see
        listed = False
        # 159 2026-11-18 23:14: a three-tool answer streamed for 180 s and ended with no text at all,
        # so the chat showed an empty bubble and nothing said why. Count what came, and say so.
        wrote, finish, thought = False, None, None
        # The status is 200 before the model starts, so a failure after that comes inside the stream: as an error event,
        # or as text that is no event at all. Both were skipped with the lines that hold no choices, and the chat said
        # only "finish_reason=없음". `stray` is a guess, used where nothing says the answer ended well.
        error, stray, event, ended = "", [], "", False
        try:
            for line in response.iter_lines():
                if not line:
                    event = ""  # a blank line ends the event: a name that came with no data is not the next one's
                    continue
                field, colon, value = line.partition(":")
                if colon and field in ("event", "id", "retry", ""):  # "" is a comment (": keep-alive")
                    if field == "event":
                        event = value.strip()
                    continue
                if colon and field == "data":
                    chunk_str = value.strip()
                    named, event = event, ""
                else:
                    chunk_str, named = line.strip(), ""

                if chunk_str == "[DONE]":
                    ended = True
                    break

                try:
                    chunk = json.loads(chunk_str)
                except ValueError:
                    chunk = chunk_str
                found = self._error_in(chunk, named == "error")
                if found:
                    logger.error(f"pais pipe: PAIS sent an error in the stream: {found}")
                    error = error or found
                if not isinstance(chunk, dict):
                    # Not under another event's name ("event: ping"), nor a keep-alive. One word as an event's data
                    # ("data: Unauthorized") is kept as such: it counts only where no text came. Bounded: an error
                    # page can be long.
                    word = field == "data" and not re.search(r"\s", str(chunk))
                    if (not found and not re.fullmatch(r"ping|pong|keep-?alive|heartbeat", chunk_str, re.I)
                            and named in ("", "message") and len(stray) < 200):
                        stray.append((word, chunk_str[:20 * self.ERROR_CHARS]))
                    continue

                choices = chunk.get("choices") or []
                if not choices:
                    continue

                finish = choices[0].get("finish_reason") or finish
                delta = choices[0].get("delta") or {}
                for key in ("reasoning_content", "reasoning"):
                    if delta.get(key) is not None:  # vLLM-style servers send null when nothing came
                        thought = (thought or 0) + len(delta.get(key) or "")
                content = delta.get("content")
                if content:
                    if filt is not None:
                        content = filt.feed(content)
                    if cite is not None and content:
                        content = cite.feed(content)
                    if content:
                        wrote = wrote or bool(content.strip())
                        content = watch.feed(content)
                    if content:
                        yield content

            if filt is not None:
                tail = filt.flush(finish == "length")
                if cite is not None and tail:
                    tail = cite.feed(tail)
                if tail:
                    wrote = wrote or bool(tail.strip())
                    tail = watch.feed(tail)
                if tail:
                    yield tail
                self._remember(hide, filt.items)
                listed = bool(filt.items) or filt.state == "list"
                filt = None  # remembered; the finally below must not forget it
            if cite is not None:
                tail, cite = cite.flush(), None
                if tail:
                    wrote = wrote or bool(tail.strip())
                    tail = watch.feed(tail)
                if tail:
                    yield tail
            tail = watch.finish()
            if tail:
                yield tail
            if wrote and finish == "length" and not listed:
                yield self.CUT_LINE
            said = "\n".join(text for word, text in stray if not (word and wrote)).strip()
            if not error and said and not (wrote and (ended or finish)):
                error = self._error_in_text(said)
                logger.error(f"pais pipe: the stream held text that is no event: {error}")
            if not wrote:
                hidden = len(self._next_lists.get(hide) or []) if hide else 0
                logger.warning(f"pais pipe: empty answer (finish_reason={finish}, "
                               f"reasoning {'not sent' if thought is None else f'{thought} chars'}, "
                               f"hidden next-list items {hidden})")
                yield self.empty_answer(finish, thought, error)
            elif error:
                yield self.error_line(error)

        except Exception as e:
            logger.error(f"스트리밍 처리 중 오류: {self._safe(e)}")
            held = watch.held + (cite.flush() if cite is not None else "")
            if held:  # the start of a line that was waiting for its end
                yield held
            yield f"\n\nError during streaming: {self._safe(e)}"
            if error:  # why the stream broke off, when PAIS had said so
                yield self.error_line(error)
        finally:
            # A stream that broke off or was cancelled: forget the chat's earlier list,
            # or the chips of the answer before would show under this one.
            if filt is not None and hide:
                self._next_lists.pop(hide, None)
            response.close()
