"""이름의 첫 라벨: 짧은 이름으로 부른 객체("esx08")를 FQDN 으로 등록된 객체(esx08.rainbow.lab)와 짝지을 때 견주는 부분.
The first label of a name, what is compared when an object registered by its FQDN is asked for by its short name.

IP 로 등록된 객체는 점 앞이 이름이 아니다: 10.10.10.8 을 물으면 "10" 끼리 같아 10.10.20.8 의 값이 함께 나오고, 없는 10.10.10.99 에 다른
호스트의 표가 나왔다(2026-12-24). 주소는 전체가 이름이다.
What stands before the first dot of an address is no name: asked for 10.10.10.8 the answer held 10.10.20.8 too, and 10.10.10.99, which is
not registered, got another host's table. An address is its own label.
"""
from __future__ import annotations

import re
from typing import Any

_ADDRESS = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)")


def first_label(name: Any) -> str:
    text = str(name or "").strip().lower()
    return text if _ADDRESS.match(text) else text.split(".")[0]
