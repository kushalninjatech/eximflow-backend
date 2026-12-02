"""Runs a case's turns one at a time (ADR 0210 §4.2, ADR 0211).

The `eximflow.desks.turn` task calls `DeskTurnRunner.run`. A Redis lock per case makes it
single-flight: a second trigger while a turn runs only sets a re-run flag, and the holder runs
one more turn when it finishes. A stale turn is re-planned at once (at most `MAX_REPLANS`
times; after that the case wakes again after the coalescing window).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from pydantic import JsonValue

from app.ai.desks.runtime import DeskRuntime, TurnOutcome
from app.clients.locks.base import LockStore
from app.core import clock
from app.core.desk_constants import COALESCE_WINDOW, MAX_REPLANS, TURN_LOCK_TTL_S, TurnTrigger
from app.core.logging import get_logger
from app.core.tenancy import TenantContext

log = get_logger("desks.runner")

# A burst of triggers never runs more turns than this in one task.
MAX_RUNS = MAX_REPLANS + 2


def lock_key(ctx: TenantContext, case_id: uuid.UUID) -> str:
    return f"desk:case:{ctx.tenant_id}:{case_id}"


class DeskTurnRunner:
    def __init__(self, runtime: DeskRuntime, locks: LockStore) -> None:
        self._runtime = runtime
        self._locks = locks

    async def run(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        *,
        trigger: TurnTrigger,
        trigger_ref: Mapping[str, JsonValue] | None = None,
    ) -> list[TurnOutcome]:
        key = lock_key(ctx, case_id)
        rerun = f"{key}:rerun"
        token = await self._locks.acquire(key, TURN_LOCK_TTL_S)
        if token is None:
            # A turn is running: it runs once more when it ends, and sees this change.
            await self._locks.set_flag(rerun, TURN_LOCK_TTL_S)
            log.info("desk_turn_coalesced", case_id=str(case_id))
            return []
        outcomes: list[TurnOutcome] = []
        replans = 0
        ref: dict[str, JsonValue] = dict(trigger_ref or {})
        try:
            while len(outcomes) < MAX_RUNS:
                outcome = await self._runtime.run_turn(
                    ctx, case_id, trigger=trigger, trigger_ref=ref
                )
                outcomes.append(outcome)
                if outcome.replan and replans < MAX_REPLANS:
                    replans += 1
                    trigger = TurnTrigger.REPLAN
                    ref = {"replans": str(outcome.turn_id)}
                    continue
                if outcome.replan:
                    await self._runtime.request_wake(
                        ctx, case_id, at=clock.now() + COALESCE_WINDOW, trigger=TurnTrigger.REPLAN
                    )
                if await self._locks.take_flag(rerun):
                    trigger, ref = TurnTrigger.EVENT, {}
                    continue
                break
        finally:
            await self._locks.release(key, token)
        return outcomes
