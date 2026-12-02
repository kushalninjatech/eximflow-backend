"""The desk turn task (ADR 0211): registration, tenant context, retry when locks are down."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import pytest
from celery.exceptions import Retry

from app.ai.desks.runtime import TurnOutcome
from app.clients.locks.base import LockStoreUnavailableError
from app.core.desk_constants import DESK_TURN_TASK, TurnStatus, TurnTrigger
from app.core.tenancy import TenantContext
from app.workers import desks
from app.workers.base import TENANT_KWARG


class FakeRunner:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[TenantContext, uuid.UUID, TurnTrigger, Mapping[str, Any]]] = []
        self.error = error

    async def run(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        *,
        trigger: TurnTrigger,
        trigger_ref: Mapping[str, Any] | None = None,
    ) -> list[TurnOutcome]:
        if self.error is not None:
            raise self.error
        self.calls.append((ctx, case_id, trigger, dict(trigger_ref or {})))
        return [TurnOutcome(case_id, uuid.uuid4(), TurnStatus.COMPLETED)]


def test_the_task_is_registered_on_the_ai_queue() -> None:
    from app.workers.celery_app import celery_app

    assert DESK_TURN_TASK in celery_app.tasks


def test_the_task_runs_turns_with_the_tenant(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(desks, "build_runner", lambda: runner)
    case_id = uuid.uuid4()
    result = desks.run_desk_turn(
        case_id=str(case_id),
        trigger="event",
        trigger_ref={"event_id": "e1"},
        **{TENANT_KWARG: tenant_a.model_dump(mode="json")},
    )
    assert result["turns"][0]["status"] == "completed"
    [(ctx, seen_case, trigger, ref)] = runner.calls
    assert (ctx, seen_case, trigger, ref) == (
        tenant_a,
        case_id,
        TurnTrigger.EVENT,
        {"event_id": "e1"},
    )


def test_an_unknown_trigger_is_read_as_a_timer(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(desks, "build_runner", lambda: runner)
    desks.run_desk_turn(
        case_id=str(uuid.uuid4()),
        trigger="nonsense",
        **{TENANT_KWARG: tenant_a.model_dump(mode="json")},
    )
    assert runner.calls[0][2] is TurnTrigger.TIMER


def test_a_lock_store_outage_retries_later(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    monkeypatch.setattr(
        desks, "build_runner", lambda: FakeRunner(LockStoreUnavailableError("down"))
    )
    countdowns: list[int] = []

    def retry(*, countdown: int) -> Retry:
        countdowns.append(countdown)
        return Retry("retry later")

    monkeypatch.setattr(desks.run_desk_turn, "retry", retry)
    with pytest.raises(Retry):
        desks.run_desk_turn(
            case_id=str(uuid.uuid4()), **{TENANT_KWARG: tenant_a.model_dump(mode="json")}
        )
    assert countdowns == [desks.LOCK_RETRY_S]


def test_the_task_refuses_to_run_without_a_tenant() -> None:
    from app.core.tenancy import NoTenantContextError

    with pytest.raises(NoTenantContextError):
        desks.run_desk_turn(case_id=str(uuid.uuid4()))


def test_build_runner_assembles_the_real_pieces() -> None:
    runner = desks.build_runner()
    assert runner is not None
