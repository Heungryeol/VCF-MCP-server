"""제품의 보안 인증(CC 인증·보안기능확인서·CSAP) 질문 -- 로그가 답하지 않는다.

이 서버는 어떤 문장이든 읽을 로그 창을 잡아 요약을 낸다. 그래서 "VCF 가 CC 인증 받았어?" 에도 지난 24시간
로그 요약(GPU Xid 79 등)이 답으로 나갔다 -- 인증 제도와 무관한 표가 "답" 이 되는, 조용히 틀린 쪽이다(#230,
2026-11-03). 인증은 매년 KISA 에 직접 받아 처리하는 서류이고 어느 제품의 API·로그에도 없다. NSX·vCenter·Ops
서버와 같은 말로 같은 답을 주되 소유 제품은 말하지 않는다.

A product's security certification is in no product's API or log. This server turns any sentence into a log
window and a summary, so a certification question came back as an unrelated GPU-error table (#230). Same words and
sentence as the NSX, vCenter and Operations servers; no owner is named.
"""
from __future__ import annotations

import re

_WORDS = ("commoncriteria", "공통평가기준", "보안기능확인서",
          "csap취득", "csap인증서", "국정원검증", "검증필암호", "암호모듈검증", "kcmvp")
# 패턴은 글자만 남긴 꼴이 아니라 **원문**에서 본다. 글자만 남기면 "vSphere CC 인증" 이 "vspherecc인증" 이
# 되어 cc 앞 글자가 e 가 되고, "ecc인증서"(타원곡선)를 빼려던 (?<!e) 가 e 로 끝나는 제품 이름을 전부 함께
# 뺐다 -- vSphere·VMware·Edge·Appliance 가 모두 빠지고, 반대로 "xcc인증서"(Lenovo XCC BMC)는 걸렸다
# (QA 2026-11-03, F1·F6). 원문에서는 CC 앞이 글자가 아닐 때만 받으면 된다. 맨 "csap인증" 은 쓰지 않는다
# -- 인증이 이유일 뿐인 기능 질문을 빼앗는다.
# Read on the ORIGINAL text: in the letters-only form every product name ending in "e" looked like "ecc".
_PATTERNS = tuple(re.compile(p) for p in (r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*인증", r"(?<![a-z])c[\s\-.'\"()·]*c[\s\-.'\"()·]*certification",
                                          r"csap\s*인증\s*(?:받|현황|여부|취득|유효|만료|상태)"))

CERT_REPLY = ("제품의 보안 인증(CC 인증·보안기능확인서·CSAP)은 이 서버가 답하지 않습니다 — 장비 API 나 "
              "제품 매뉴얼에 있는 값이 아니라, 매년 인증기관을 통해 직접 발급·갱신하는 서류입니다.\n\n"
              "확인 방법:\n"
              "1. 국내 보안기능확인서·CC 인증: KISA(한국인터넷진흥원) 인증 절차로 직접 확인·신청합니다. "
              "발급 이력과 유효기간은 그 인증서 원본이 기준입니다.\n"
              "2. 국제 Common Criteria 인증 범위·버전: Broadcom 담당 영업 또는 기술 담당자에게 "
              "해당 제품·버전의 인증 현황 자료를 요청하세요.\n"
              "3. 이 서버는 이 환경의 로그만 읽습니다(예: \"지난 24시간 오류 로그\", "
              "\"NSX 지난 1시간 오류 로그\").")


def asks_security_certification(request: str) -> bool:
    """Does the sentence ask about a product's CC / 보안기능확인서 / CSAP certification?"""
    text = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    if not text:
        return False
    # 낱말은 글자만 남긴 꼴에서, 패턴은 원문에서(위 주석).
    # Words on the letters-only form, patterns on the original.
    return any(w in text for w in _WORDS) or any(p.search((request or "").lower()) for p in _PATTERNS)
