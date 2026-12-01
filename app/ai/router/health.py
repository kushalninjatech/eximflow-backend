"""Per-provider circuit breaker (process-local).

After `failure_threshold` consecutive transient failures a provider is skipped for `open_s`
seconds; then one call is let through (half-open) and a success closes the circuit. The router
falls back to other providers meanwhile, and defers the run when none is left.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core import clock


@dataclass
class _State:
    failures: int = 0
    open_until: datetime | None = None


class ProviderHealth:
    def __init__(self, *, failure_threshold: int = 3, open_s: float = 30.0) -> None:
        self._threshold = failure_threshold
        self._open = timedelta(seconds=open_s)
        self._states: dict[str, _State] = {}

    def available(self, provider: str) -> bool:
        state = self._states.get(provider)
        return state is None or state.open_until is None or state.open_until <= clock.now()

    def retry_after_s(self, provider: str) -> float | None:
        state = self._states.get(provider)
        if state is None or state.open_until is None:
            return None
        remaining = (state.open_until - clock.now()).total_seconds()
        return max(remaining, 0.0)

    def record_success(self, provider: str) -> None:
        self._states.pop(provider, None)

    def record_failure(self, provider: str) -> None:
        state = self._states.setdefault(provider, _State())
        state.failures += 1
        if state.failures >= self._threshold:
            state.open_until = clock.now() + self._open
