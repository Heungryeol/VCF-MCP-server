"""지금 이 프로세스가 실제로 적재한 소스의 지문.

배포가 됐는지 확인하려고 파일을 해싱하다가, 압축을 푼 자리를 해싱하고
배포됐다고 착각한 적이 있다. 디스크의 어느 경로를 재느냐는 사람이 정하는
것이고 그래서 틀릴 수 있다. 이 모듈은 인터프리터가 실제로 읽어들인 패키지
디렉터리를 잰다. 서버가 스스로 답하므로 착각할 여지가 없다.
"""
from __future__ import annotations

import hashlib
import os
from typing import Optional

_cached: Optional[str] = None


def source_hash() -> str:
    """적재된 product_mcp 패키지의 .py 파일들에 대한 짧은 해시.

    Hashes the name and bytes of every .py file in the package directory the
    interpreter actually imported, in sorted order. Computed once and cached
    for the lifetime of the process.

    Returns:
        Twelve hex characters, or "unknown" when the directory cannot be
        read.
    """
    global _cached
    if _cached is not None:
        return _cached
    root = os.path.dirname(os.path.abspath(__file__))
    digest = hashlib.sha256()
    try:
        for name in sorted(os.listdir(root)):
            if not name.endswith(".py"):
                continue
            digest.update(name.encode())
            with open(os.path.join(root, name), "rb") as handle:
                digest.update(handle.read())
        _cached = digest.hexdigest()[:12]
    except OSError:
        _cached = "unknown"
    return _cached
