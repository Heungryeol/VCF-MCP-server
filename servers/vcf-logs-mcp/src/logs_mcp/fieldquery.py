"""로그 줄 안의 값으로 거르거나 세는 질문 -- 값 조건으로 거르는 분석은 이 서버가 하지 않는다(건수 세기는 aggregate.py).

이 서버는 로그 줄을 오류 패턴으로 묶어 건수를 내고, 줄이 많으면 앞 1,000줄·뒤 1,000줄만 읽는다. 줄 안의 필드를
값으로 꺼내(ServerTime 60초 넘는 줄) 시간대별·클라이언트 IP별로 세는 일은 하지 않는다. 그런데 문장을 아무거나
받아 24시간 요약을 내서, "HttpResponse.ServerTime 이 60초 넘는 로그를 시간대별로 몇 건" 에 전체 호스트의 일반 오류
요약과 최신 10줄이 답으로 나갔다(159 랩 2026-11-19, 고객 LB 지연 문의 점검) -- 못 한다는 말이 없어 맞는 답으로 읽힌다.

This server groups lines by error pattern and reads only the first and last 1,000 lines of a large window. A question
that filters on a value inside the line (ServerTime over 60 s) or counts per hour or per client got an unrelated
24-hour error summary. It now says it cannot, and what it can do instead.
"""
from __future__ import annotations

import re

# 접속 로그의 필드 이름: 문장에 이 이름이 있으면 줄 안의 값을 묻는 것이다.
# Field names of an access log: named in the sentence, the value inside the line is what is asked.
_FIELD = re.compile(r"(?<![a-z0-9_])(?:httpresponse\.\w+|servertime|totaltime|responsetime|requesttime|upstreamtime"
                    r"|backendtime|clientip|client_ip)(?![a-z0-9_])", re.I)
# 값으로 거르거나 묶어 세는 말.
_ASKS = re.compile(r"별(?:로|\s)|별$|넘는|넘은|이상|초과|큰\s*요청|느린\s*요청|오래\s*걸린|몇\s*건|모아|집계|"
                   r"\bgroup\b|\bcount\b|\bper\b|\btop\b", re.I)
# 이름 없이 "60초 넘는 로그를 시간대별로": 시간 기준 + 로그 + 묶음.
_DURATION = re.compile(r"\d+\s*(?:초|ms|밀리\s*초|seconds?|secs?)\s*(?:넘|이상|초과|보다)", re.I)
_BY = re.compile(r"별(?:로|\s)|별$|\bper\b|\bgroup\b", re.I)
_LOG = re.compile(r"로그|logs?\b", re.I)
# 값의 크기로 거르는 말: 저장소에 값 범위로 거르는 질의가 되는지 확인하지 않았다(159 랩 2026-11-19 에는 이 필드가 없었다).
# A filter on a field's value; a range filter on an extracted field has not been run against a store.
THRESHOLD = re.compile(_DURATION.pattern + r"|넘는|넘은|넘게|이상|초과|이하|미만|큰\s*요청|느린\s*요청|오래\s*걸린"
                       r"|\bover\b|\babove\b", re.I)

FIELD_REPLY = ("로그 줄 안의 값(ServerTime·TotalTime 같은 필드)이 얼마 이상인 줄만 거르는 분석은 "
               "이 서버가 하지 않습니다(not supported). 이 서버는 로그 줄을 오류 패턴으로 묶어 건수를 내고, 줄이 많으면 "
               "앞 1,000줄·뒤 1,000줄만 읽어서, 그 줄로 세면 맞지 않는 숫자가 됩니다.\n\n"
               "이 서버로 할 수 있는 것:\n"
               "1. 문구가 들어간 줄 찾기 — '\"ServerTime\" 들어간 로그 찾아줘'. 줄 안의 값을 직접 볼 수 있습니다.\n"
               "2. 호스트·기간별 오류 요약 — '지난 24시간 오류 로그'.\n"
               "3. 건수 세기(저장소가 전체 줄을 세어 줌) — '지난 24시간 호스트별 로그 몇 건', "
               "'\"ServerTime\" 들어간 로그 시간대별로 몇 건', 'ServerTime 값별로 몇 건'.\n\n"
               "값이 큰 줄만 거르는 것은 VCF Operations for Logs 화면(Explore Logs)에서 필드를 추출해 보세요.")


def asks_field_analysis(request: str) -> bool:
    """Does the sentence filter or group the log lines on a value inside them?"""
    r = request or ""
    if _FIELD.search(r):
        return bool(_ASKS.search(r))
    return bool(_LOG.search(r) and _DURATION.search(r) and _BY.search(r))
