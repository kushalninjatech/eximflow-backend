"""AI credits pause automatic work (#709): while credits stop AI (0 in `pause` mode, or the
runaway cap), an action that would run on its own waits in Approvals with route reason
`allowance_exhausted` (no new reason in V1), and a queued document reading closes `skipped` with
the credit reason, without a model call, so a person enters its fields by hand."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.core import clock
from app.core.ai_usage import Meter
from app.core.approval_constants import ApprovalRoute, RouteReason
from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.workers import extraction as extraction_worker
from tests.integration.ai_credits.support import grant
from tests.integration.ai_credits.test_pause_at_zero import pause_mode, set_policy, use_up
from tests.integration.ai_usage.support import new_key, record
from tests.integration.approvals.conftest import (
    NOW,
    ai_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
)
from tests.integration.approvals.conftest import set_policy as allow_automatic
from tests.integration.conftest import Workspace

D = Decimal
QUESTIONS = Meter.ASSISTANT_QUESTIONS  # 2 credits each


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[None]:
    # A weekday morning outside quiet hours (as the approvals tests).
    with clock.frozen_at(NOW):
        yield


async def test_automatic_action_waits_in_approvals(ws: Workspace) -> None:
    forwarder = await make_recipient(ws)
    await mark_contacted(ws, forwarder)
    await allow_automatic(ws)
    await pause_mode(ws)
    await grant(ws, 10)
    first = await propose(ws, proposal(forwarder))
    assert first.route is ApprovalRoute.AUTO_WITH_UNDO  # credits left: runs on its own

    await record(ws, QUESTIONS, 5, new_key(QUESTIONS), feature="purser")  # 0 left
    held = await propose(ws, proposal(forwarder, summary="Second reminder"))
    assert held.route is ApprovalRoute.REQUIRE_APPROVAL
    assert held.route_reason is RouteReason.ALLOWANCE_EXHAUSTED
    assert held.outbox_item_id is None
    assert held.approval.status == "pending"


async def test_automatic_action_waits_at_the_runaway_cap(ws: Workspace) -> None:
    forwarder = await make_recipient(ws)
    await mark_contacted(ws, forwarder)
    await allow_automatic(ws)
    # Continue mode (the default) with a cap of 1 x the 10 credits this cycle.
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(1))
    await grant(ws, 10)
    await record(ws, QUESTIONS, 4, new_key(QUESTIONS), feature="purser")  # 8 of 10
    assert (await propose(ws, proposal(forwarder))).route is ApprovalRoute.AUTO_WITH_UNDO
    await record(ws, QUESTIONS, 1, new_key(QUESTIONS), feature="purser")  # 10: at the cap
    held = await propose(ws, proposal(forwarder, summary="Second reminder"))
    assert held.route is ApprovalRoute.REQUIRE_APPROVAL
    assert held.route_reason is RouteReason.ALLOWANCE_EXHAUSTED


async def test_continue_mode_at_zero_keeps_actions_automatic(ws: Workspace) -> None:
    forwarder = await make_recipient(ws)
    await mark_contacted(ws, forwarder)
    await allow_automatic(ws)
    await use_up(ws)  # default policy: AI carries on at 0
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO


class _Runner:
    """Stands in for the extraction runner: records what the worker asks of it."""

    def __init__(self) -> None:
        self.skipped: list[tuple[uuid.UUID, str]] = []
        self.ran: list[uuid.UUID] = []

    async def skip(self, ctx: TenantContext, run_id: uuid.UUID, *, reason: str) -> bool:
        self.skipped.append((run_id, reason))
        return True

    async def run(self, ctx: TenantContext, run_id: uuid.UUID, **kw: Any) -> ExtractionStatus:
        self.ran.append(run_id)
        return ExtractionStatus.SUCCEEDED


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch, ws: Workspace) -> _Runner:
    """The worker on the test database (the real AI switches and credits), with a runner that
    records the outcome instead of reading."""
    stub = _Runner()
    monkeypatch.setattr(extraction_worker, "session_factory", lambda: ws.sessions)
    monkeypatch.setattr(extraction_worker, "build_runner", lambda sessions: stub)
    return stub


async def test_extraction_skips_when_exhausted(ws: Workspace, runner: _Runner) -> None:
    await pause_mode(ws)
    await use_up(ws)
    run_id = uuid.uuid4()
    status = await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert status is ExtractionStatus.SKIPPED
    assert runner.skipped == [(run_id, "credits_exhausted")]
    assert runner.ran == []


async def test_extraction_skips_at_the_runaway_cap(ws: Workspace, runner: _Runner) -> None:
    await set_policy(ws, monthly_grant=D(0), runaway_multiple=D(1))
    await use_up(ws)  # 2 of 2: at the cap
    run_id = uuid.uuid4()
    assert await extraction_worker.run_extraction(ai_ctx(ws), run_id) is ExtractionStatus.SKIPPED
    assert runner.skipped == [(run_id, "credits_cap_reached")]


async def test_extraction_runs_in_continue_mode_at_zero(ws: Workspace, runner: _Runner) -> None:
    await use_up(ws)
    run_id = uuid.uuid4()
    await extraction_worker.run_extraction(ai_ctx(ws), run_id)
    assert runner.ran == [run_id]
    assert runner.skipped == []
