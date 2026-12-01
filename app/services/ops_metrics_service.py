"""Collects the cell's operational gauges every 30 s (beat -> `eximflow.ops.collect_metrics`):
queue depth per Celery queue, outbox items per status and timer lag. Each value goes to the OTel
gauges and to one structured log line (`ops_metrics`), so alerts work with or without a metrics
backend (docs/runbooks)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core import metrics
from app.core.constants import OutboxStatus
from app.core.logging import get_logger

log = get_logger("ops")

# Alert thresholds the runbooks refer to.
TIMER_LAG_ALERT_S = 120.0


class OpsCounts(Protocol):
    async def outbox_status_counts(self) -> dict[str, int]: ...

    async def timer_lag_seconds(self, now: datetime) -> float: ...


class QueueDepths(Protocol):
    async def depths(self, queues: Sequence[str]) -> dict[str, int]: ...


@dataclass(frozen=True)
class OpsSnapshot:
    queue_depth: dict[str, int]
    outbox: dict[str, int]
    timer_lag_s: float

    @property
    def timer_lag_alert(self) -> bool:
        return self.timer_lag_s > TIMER_LAG_ALERT_S


class OpsMetricsService:
    def __init__(
        self,
        counts: Callable[[], AbstractAsyncContextManager[OpsCounts]],
        queues: QueueDepths,
        queue_names: Sequence[str],
    ) -> None:
        self._counts = counts
        self._queues = queues
        self._names = tuple(queue_names)

    async def collect(self, now: datetime) -> OpsSnapshot:
        async with self._counts() as repo:
            outbox = await repo.outbox_status_counts()
            lag = await repo.timer_lag_seconds(now)
        depths = await self._queues.depths(self._names)
        for queue, depth in depths.items():
            metrics.set_queue_depth(queue, depth)
        for status in (*(s.value for s in OutboxStatus), *outbox):
            metrics.set_outbox_items(status, outbox.get(status, 0))
        metrics.set_timer_lag(lag)
        snapshot = OpsSnapshot(depths, outbox, lag)
        log.info(
            "ops_metrics",
            queue_depth=depths,
            outbox_items=outbox,
            timer_lag_s=round(lag, 1),
            timer_lag_alert=snapshot.timer_lag_alert,
        )
        return snapshot
