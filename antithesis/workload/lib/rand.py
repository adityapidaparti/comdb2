"""Deterministic randomness for the comdb2 workload.

All workload randomness must go through Antithesis's random module so that
Antithesis can replay timelines exactly. Outside Antithesis the same module
falls back to Python's `random`. We wrap the SDK calls here so the rest of
the workload doesn't have to know whether it's running under Antithesis.
"""

from __future__ import annotations

from typing import Sequence, TypeVar

from antithesis.random import get_random, random_choice

_T = TypeVar("_T")


def randint(lo: int, hi: int) -> int:
    """Return an integer N with lo <= N <= hi (inclusive both ends).

    Uses get_random() (a uint64) modulo the range. Bias from modulo is
    negligible for the small ranges (≤ 16) the workload uses.
    """
    if hi < lo:
        raise ValueError(f"randint: hi ({hi}) < lo ({lo})")
    span = hi - lo + 1
    return lo + int(get_random() % span)


def choice(seq: Sequence[_T]) -> _T:
    """Pick one element from a non-empty sequence."""
    if not seq:
        raise IndexError("choice from an empty sequence")
    return random_choice(list(seq))


def jitter_seconds(low: float, high: float) -> float:
    """Float in [low, high). Useful for inter-op stagger."""
    if high <= low:
        return low
    span_us = int((high - low) * 1_000_000)
    delta = get_random() % span_us
    return low + (delta / 1_000_000)
