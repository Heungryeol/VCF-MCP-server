"""fastmcp's tool caches, emptied before a test builds another gateway (#1118, CI memory).

fastmcp keeps every tool function it has seen in two lru_caches of 5,000 entries each
(`fastmcp.server.dependencies.without_injected_parameters`, `fastmcp.utilities.types.get_cached_typeadapter`).
The tests' labs define their tools as fresh closures over the products' real services, so every lab built stayed
alive through those caches -- about 6 MB each with its own Operations spec index. CI's "Gateway tests" step runs the
gateway modules in one process and was killed for memory (exit 137) on self-hosted runners running several jobs.
#1118 cleared them in test_issues_password's lab only (that module's peak 1205 -> 292 MB); this is the one copy every
shared lab and builder calls.

(한국어: fastmcp 가 도구 함수를 lru_cache 두 개에 5,000개씩 붙잡아 시험이 만든 Lab 이 풀리지 않는다 — 게이트웨이를
만들기 전에 비운다. 캐시는 스키마 계산을 아낄 뿐이고, 이미 만든 Lab 은 자기 어댑터를 들고 있다.)
"""


def forget_tool_caches() -> None:
    # getattr: a fastmcp without either cache (renamed or removed) leaves nothing to free, and the tests go on.
    try:
        from fastmcp.server import dependencies
        from fastmcp.utilities import types
    except ImportError:
        return
    for cached in (getattr(dependencies, "without_injected_parameters", None),
                   getattr(types, "get_cached_typeadapter", None)):
        if hasattr(cached, "cache_clear"):
            cached.cache_clear()
