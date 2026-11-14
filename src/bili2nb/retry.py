"""Bounded exponential backoff, only for errors that are safe to repeat."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t

RETRYABLE = ("RATE_LIMITED", "NETWORK_ERROR")
MAX_ATTEMPTS = 8  # bounded: 1 try + 7 backoff retries, then fail with a resumable job
BASE_DELAY = 2.0  # delays 2, 4, 8, 16, 30, 30, 30 s (+ jitter)
MAX_DELAY = 30.0
JITTER = 0.2  # up to +20 % so retries of parallel runs do not line up


def default_jitter() -> float:
    """Fraction (0..JITTER) added to a delay. Tests replace this with a constant."""
    return random.random() * JITTER


def backoff_delay(i: int, base: float = BASE_DELAY, jitter: Callable[[], float] | None = None) -> float:
    """Delay before retry number i+1: base*2**i capped at MAX_DELAY, then plus jitter."""
    j = (jitter or default_jitter)()
    return min(MAX_DELAY, base * (2**i)) * (1.0 + j)


def with_backoff(
    fn: Callable[[], object],
    what: str,
    *,
    log: Callable[[str], None],
    sleep: Callable[[float], None] = time.sleep,
    base: float = BASE_DELAY,
    jitter: Callable[[], float] | None = None,
    on_event: Callable[[str], None] | None = None,
):
    """`on_event` receives secret-free diagnostic lines (failure detail + chosen delay) for the job log."""
    for i in range(MAX_ATTEMPTS):
        try:
            return fn()
        except Bili2nbError as e:
            final = e.code not in RETRYABLE or i == MAX_ATTEMPTS - 1
            if on_event:
                on_event(f"{what}: attempt {i + 1}/{MAX_ATTEMPTS} failed: {e.code}"
                         f"{' - ' + e.detail if e.detail else ''}"
                         f"{'' if final else ' (will retry)'}")
            if final:
                raise
            delay = backoff_delay(i, base, jitter)
            log(t(f"  {what}: {e.code}，{delay:.0f}s 后重试 ({i + 1}/{MAX_ATTEMPTS - 1})…",
                  f"  {what}: {e.code}, retrying in {delay:.0f}s ({i + 1}/{MAX_ATTEMPTS - 1})…"))
            if on_event:
                on_event(f"{what}: retry {i + 1}/{MAX_ATTEMPTS - 1} in {delay:.1f}s")
            sleep(delay)
    raise AssertionError("unreachable")
