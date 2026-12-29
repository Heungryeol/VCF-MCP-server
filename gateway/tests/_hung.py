"""How long the gateway stood waiting for a product that hangs.

A lab's hung product never answers. A test that timed the whole answer timed the runner too: the 6 s of the vMotion summary were 7 on a busy one,
the 3 s of a topology 3.5, with every wait cut off when it should be. A lab hangs with `hang`, and `waits` has when each of those began and was
given up. Only those: a first version took every long sleep in the process for one, and fastmcp's own worker sleeps 75 s beside the lab from
pydocket 0.36 on (CI run 51881202723, five waits where the lab had four).

(한국어: 답 전체의 시간이 아니라, 멈춘 제품을 기다린 시간만 잰다. 랩이 `hang` 으로 멈춘 것만 세고 라이브러리의 긴 잠은 세지 않는다.)
"""
import asyncio
import contextlib
import time

HANG = 30                                                                   # seconds, past every limit a test sets
_OPEN = []


class Waits(list):
    """(began, given up) of each hung call."""

    @property
    def span(self):
        return max(end for _, end in self) - min(began for began, _ in self)


async def hang():
    """What a lab's product that never answers does."""
    into, began = list(_OPEN), time.monotonic()                             # those open now: a call left over from before is none of theirs
    try:
        await asyncio.sleep(HANG)
    finally:
        for waited in into:
            waited.append((began, time.monotonic()))


@contextlib.contextmanager
def waits():
    found = Waits()
    _OPEN.append(found)
    try:
        yield found
    finally:
        _OPEN[:] = [one for one in _OPEN if one is not found]
