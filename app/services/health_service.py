"""Readiness: every dependency answers within the timeout. Runs the checks concurrently."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

from app.core import copy
from app.core.constants import DependencyName
from app.core.logging import get_logger
from app.schemas.health import DependencyStatus, Readiness

log = get_logger("health")

Check = Callable[[], Awaitable[object]]


class HealthService:
    def __init__(self, checks: Mapping[DependencyName, Check], *, cell_id: str, timeout_s: float):
        self._checks = checks
        self._cell_id = cell_id
        self._timeout_s = timeout_s

    async def readiness(self) -> Readiness:
        results = await asyncio.gather(
            *(self._run(name, check) for name, check in self._checks.items())
        )
        deps = dict(zip(self._checks, results, strict=True))
        ok = all(d.status == "ok" for d in deps.values())
        return Readiness(
            status="ok" if ok else "degraded",
            message=copy.HEALTH["ok" if ok else "degraded"],
            cell_id=self._cell_id,
            dependencies=deps,
        )

    async def _run(self, name: DependencyName, check: Check) -> DependencyStatus:
        started = time.perf_counter()
        try:
            await asyncio.wait_for(check(), timeout=self._timeout_s)
        except Exception as exc:  # noqa: BLE001 - any failure means "not ready"
            log.warning("readiness_check_failed", dependency=name, error_type=type(exc).__name__)
            return DependencyStatus(
                status="error", latency_ms=_ms_since(started), error=type(exc).__name__
            )
        return DependencyStatus(status="ok", latency_ms=_ms_since(started))


def _ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
