"""The desk registry and the single-flight turn runner (ADR 0211)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import pytest

from app.ai.desks.registry import DeskRegistry, default_registry, desks
from app.ai.desks.runner import MAX_RUNS, DeskTurnRunner, lock_key
from app.ai.desks.runtime import TurnOutcome
from app.clients.locks.base import LockStoreUnavailableError
from app.clients.locks.fake import MemoryLockStore
from app.core.constants import ActorType
from app.core.desk_constants import MAX_REPLANS, DeskKey, TurnStatus, TurnTrigger
from app.core.tenancy import TenantContext
from tests.desk_support import ProbeDesk

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
CASE = uuid.uuid4()


def test_ag1_registers_no_desk() -> None:
    assert {d.key for d in default_registry().all()} <= set(DeskKey)
    assert desks.event_types() >= frozenset()


def test_registry_lookups_and_override() -> None:
    probe = ProbeDesk()
    registry = DeskRegistry((probe,))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(ProbeDesk())
    assert registry.get(DeskKey.LOGISTICS) is probe
    assert registry.get("logistics") is probe
    assert registry.get("nope") is None
    assert registry.get(DeskKey.SALES) is None
    assert registry.opening("shipment", "shipment.created") == (probe,)
    assert registry.opening("invoice", "shipment.created") == ()
    assert registry.waking("shipment.updated") == (probe,)
    assert registry.waking("invoice.issued") == ()
    assert registry.event_types() == probe.opens_on | probe.wakes_on | {"desk.handoff"}
    assert DeskRegistry().event_types() == frozenset()
    other = ProbeDesk()
    with registry.override(other) as swapped:
        assert swapped.get(DeskKey.LOGISTICS) is other
    assert registry.get(DeskKey.LOGISTICS) is probe
    assert probe.name == "Logistics desk"


class ScriptedRuntime:
    """Stands in for `DeskRuntime`: returns scripted outcomes and records the triggers."""

    def __init__(self, *outcomes: TurnOutcome, locks: MemoryLockStore | None = None) -> None:
        self.outcomes = list(outcomes)
        self.triggers: list[tuple[TurnTrigger, Mapping[str, Any]]] = []
        self.wakes: list[TurnTrigger] = []
        self.locks = locks
        self.held_during_turn: list[bool] = []

    async def run_turn(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        *,
        trigger: TurnTrigger,
        trigger_ref: Mapping[str, Any] | None = None,
    ) -> TurnOutcome:
        self.triggers.append((trigger, dict(trigger_ref or {})))
        if self.locks is not None:
            self.held_during_turn.append(self.locks.held(lock_key(ctx, case_id)))
        if not self.outcomes:
            return TurnOutcome(case_id, uuid.uuid4(), TurnStatus.COMPLETED)
        nxt = self.outcomes.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    async def request_wake(self, ctx: TenantContext, case_id: uuid.UUID, **kw: Any) -> None:
        self.wakes.append(kw["trigger"])


def done() -> TurnOutcome:
    return TurnOutcome(CASE, uuid.uuid4(), TurnStatus.COMPLETED)


def stale() -> TurnOutcome:
    return TurnOutcome(CASE, uuid.uuid4(), TurnStatus.STALE, "stale_record", replan=True)


async def test_one_turn_holds_the_lock_and_releases_it() -> None:
    locks = MemoryLockStore()
    runtime = ScriptedRuntime(done(), locks=locks)
    outcomes = await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert [o.status for o in outcomes] == [TurnStatus.COMPLETED]
    assert runtime.held_during_turn == [True]
    assert not locks.held(lock_key(CTX, CASE))


async def test_a_second_trigger_while_a_turn_runs_only_flags_a_rerun() -> None:
    locks = MemoryLockStore()
    token = await locks.acquire(lock_key(CTX, CASE), 300)
    assert token is not None
    runtime = ScriptedRuntime()
    assert await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.EVENT) == []  # type: ignore[arg-type]
    assert runtime.triggers == []
    # The holder finishes and runs once more for the change it missed.
    await locks.release(lock_key(CTX, CASE), token)
    outcomes = await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert [t for t, _ in runtime.triggers] == [TurnTrigger.TIMER, TurnTrigger.EVENT]
    assert len(outcomes) == 2


async def test_a_stale_turn_is_replanned_at_once() -> None:
    locks = MemoryLockStore()
    first = stale()
    runtime = ScriptedRuntime(first, done())
    outcomes = await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert [o.status for o in outcomes] == [TurnStatus.STALE, TurnStatus.COMPLETED]
    assert runtime.triggers[1] == (TurnTrigger.REPLAN, {"replans": str(first.turn_id)})
    assert runtime.wakes == []


async def test_replans_are_bounded_then_the_case_wakes_later() -> None:
    locks = MemoryLockStore()
    runtime = ScriptedRuntime(*[stale() for _ in range(10)])
    outcomes = await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert len(outcomes) == MAX_REPLANS + 1
    assert len(outcomes) <= MAX_RUNS
    assert runtime.wakes == [TurnTrigger.REPLAN]
    assert not locks.held(lock_key(CTX, CASE))


async def test_the_lock_is_released_when_a_turn_raises() -> None:
    locks = MemoryLockStore()
    runtime = ScriptedRuntime(RuntimeError("boom"))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert not locks.held(lock_key(CTX, CASE))


async def test_no_turn_runs_when_the_lock_store_is_down() -> None:
    locks = MemoryLockStore()
    locks.healthy = False
    runtime = ScriptedRuntime()
    with pytest.raises(LockStoreUnavailableError):
        await DeskTurnRunner(runtime, locks).run(CTX, CASE, trigger=TurnTrigger.TIMER)  # type: ignore[arg-type]
    assert runtime.triggers == []


def test_lock_keys_carry_the_tenant() -> None:
    assert lock_key(CTX, CASE) == f"desk:case:{CTX.tenant_id}:{CASE}"
