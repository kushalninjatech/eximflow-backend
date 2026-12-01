"""Exponential backoff with equal jitter (the same policy as EximFlow's outbox, ADR 0027)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Backoff:
    base_s: float = 5.0
    cap_s: float = 900.0
    rand: Callable[[], float] = field(default=random.random, repr=False)
    attempts: int = 0

    def next_delay(self) -> float:
        """Half of the exponential step, plus a random part of the other half; never above cap."""
        step = min(self.cap_s, self.base_s * (2.0 ** min(self.attempts, 30)))
        self.attempts += 1
        return min(self.cap_s, step / 2 + self.rand() * step / 2)

    def reset(self) -> None:
        self.attempts = 0
