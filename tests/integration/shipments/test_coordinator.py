"""ShipmentCoordinator on real Postgres: concurrent proposals never lose an update and each one
bumps the version by exactly one (ADR 0002, BUILD_PROMPT §16 "two concurrent proposals")."""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core import clock
from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError, PreconditionFailedError
from app.core.shipment_constants import (
    MilestoneCode,
    OpsState,
    ShipmentStatus,
    Track,
)
from app.db.session import create_engine, tenant_session
from app.schemas.shipment import MilestoneRecord, ShipmentLineCreate, TaskCreate
from app.services.shipments.proposals import (
    LineAdded,
    MilestoneRecorded,
    RiskRefreshRequested,
    RiskSignalsUpdated,
    TaskAdded,
    TracksRefreshRequested,
    TransitionRequested,
)
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import apply, create_shipment, system_ctx

N = 20


@pytest.fixture(scope="module")
async def wide_engine(stack_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Enough connections for every concurrent writer, and patience on a loaded machine: the test
    is about row locks, not pool limits."""
    engine = create_engine(
        stack_settings.model_copy(
            update={"db_pool_size": N + 5, "db_max_overflow": 0, "db_pool_timeout_s": 300.0}
        )
    )
    yield engine
    await engine.dispose()


@pytest.fixture
def wide(ws: Workspace, wide_engine: AsyncEngine) -> Workspace:
    sessions = async_sessionmaker(wide_engine, expire_on_commit=False, autoflush=False)
    return dataclasses.replace(ws, sessions=sessions)


async def _count(ws: Workspace, sql: str, **params: object) -> int:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(sql), params)).scalar_one())


async def test_concurrent_proposals_never_lose_an_update(wide: Workspace) -> None:
    ws = wide
    shipment = await create_shipment(ws)
    sid = shipment.id

    async def task(i: int) -> int:
        result = await apply(ws, sid, TaskAdded(task=TaskCreate(title=f"Synthetic task {i}")))
        assert result.changed
        return result.shipment.version

    versions = await asyncio.gather(*(task(i) for i in range(N)))
    # Each proposal saw a distinct version: +1 each, no gaps, no repeats.
    assert sorted(versions) == list(range(2, N + 2))
    assert await _count(ws, "SELECT version FROM shipments WHERE id = :id", id=sid) == N + 1
    assert await _count(ws, "SELECT count(*) FROM tasks WHERE shipment_id = :id", id=sid) == N
    events = await _count(
        ws,
        "SELECT count(*) FROM domain_events WHERE subject_id = :id AND type = 'shipment.task_added'",
        id=sid,
    )
    assert events == N


async def test_concurrent_mixed_proposals_keep_line_numbers_unique(wide: Workspace) -> None:
    ws = wide
    shipment = await create_shipment(ws)
    sid = shipment.id
    now = clock.now()
    line = ShipmentLineCreate.model_validate(
        {"description": "Synthetic", "quantity": "1", "quantity_unit": "KGM"}
    )
    proposals = (
        [LineAdded(line=line) for _ in range(8)]
        + [
            MilestoneRecorded(
                milestone=MilestoneRecord(code=code, actual_at=now - timedelta(hours=1))
            )
            for code in (MilestoneCode.CARGO_READY, MilestoneCode.STUFFED, MilestoneCode.GATE_IN)
        ]
        + [RiskSignalsUpdated(open_blocking_discrepancies=n) for n in (1, 2)]
    )
    results = await asyncio.gather(*(apply(ws, sid, p) for p in proposals))
    assert sorted(r.shipment.version for r in results) == list(range(2, len(proposals) + 2))
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        numbers = sorted(
            r[0]
            for r in await s.execute(
                text("SELECT line_no FROM shipment_lines WHERE shipment_id = :id"), {"id": sid}
            )
        )
    assert numbers == list(range(1, 9))


async def test_two_writers_with_the_same_if_match_one_wins(wide: Workspace) -> None:
    ws = wide
    shipment = await create_shipment(ws)
    sid = shipment.id
    outcomes = await asyncio.gather(
        apply(ws, sid, TaskAdded(task=TaskCreate(title="A")), expected_version=1),
        apply(ws, sid, TaskAdded(task=TaskCreate(title="B")), expected_version=1),
        return_exceptions=True,
    )
    wins = [o for o in outcomes if not isinstance(o, BaseException)]
    losses = [o for o in outcomes if isinstance(o, PreconditionFailedError)]
    assert len(wins) == 1
    assert len(losses) == 1
    assert losses[0].details == {"current_version": 2}


async def test_concurrent_transitions_apply_once(wide: Workspace) -> None:
    ws = wide
    shipment = await create_shipment(ws)
    sid = shipment.id
    outcomes = await asyncio.gather(
        *(
            apply(
                ws,
                sid,
                TransitionRequested(track=Track.SHIPMENT, to="on_hold", reason=f"r{i}"),
            )
            for i in range(5)
        ),
        return_exceptions=True,
    )
    ok = [o for o in outcomes if not isinstance(o, BaseException)]
    refused = [o for o in outcomes if isinstance(o, ConflictError)]
    assert len(ok) == 1
    assert len(refused) == 4  # on_hold -> on_hold is illegal once the first one committed
    assert ok[0].shipment.status is ShipmentStatus.ON_HOLD
    history = await _count(
        ws, "SELECT count(*) FROM shipment_track_changes WHERE shipment_id = :id", id=sid
    )
    assert history == 1


async def test_concurrent_facts_derive_each_move_once(wide: Workspace) -> None:
    """Milestones arriving at once: the single writer derives operations exactly once per
    state reached, never twice and never backwards."""
    ws = wide
    shipment = await create_shipment(ws, trade_direction="import")
    sid = shipment.id
    now = clock.now()
    codes = (
        MilestoneCode.CARGO_READY,
        MilestoneCode.GATE_IN,
        MilestoneCode.SAILED,
        MilestoneCode.ARRIVED,
    )
    proposals = [
        MilestoneRecorded(milestone=MilestoneRecord(code=c, actual_at=now - timedelta(hours=2)))
        for c in codes
    ] + [TracksRefreshRequested() for _ in range(6)]
    results = await asyncio.gather(*(apply(ws, sid, p) for p in proposals))
    changed = [r for r in results if r.changed]
    assert len(changed) == len(codes)  # the refreshes found nothing new to derive
    assert sorted(r.shipment.version for r in changed) == list(range(2, len(codes) + 2))
    final = await apply(ws, sid, TracksRefreshRequested())
    assert not final.changed
    assert final.shipment.tracks.ops.state is OpsState.ARRIVED
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        moves = [
            (r[0], r[1])
            for r in await s.execute(
                text(
                    "SELECT from_state, to_state FROM shipment_track_changes"
                    " WHERE shipment_id = :id AND track = 'ops' ORDER BY at, id"
                ),
                {"id": sid},
            )
        ]
    # A chain without gaps or repeats, ending where the facts are.
    assert moves[0][0] == "planning"
    assert moves[-1][1] == "arrived"
    assert all(a[1] == b[0] for a, b in itertools.pairwise(moves))


async def test_no_op_proposals_do_not_bump_the_version(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    sid = shipment.id
    first = await apply(ws, sid, RiskSignalsUpdated(payment_overdue=False))
    assert not first.changed
    assert first.shipment.version == 1
    refresh = await apply(ws, sid, RiskRefreshRequested())
    assert not refresh.changed
    added = await apply(
        ws, sid, TaskAdded(task=TaskCreate(title="once"), dedupe_key="synthetic:once")
    )
    again = await apply(
        ws, sid, TaskAdded(task=TaskCreate(title="once"), dedupe_key="synthetic:once")
    )
    assert added.changed
    assert not again.changed
    assert again.subject_id == added.subject_id
    assert again.shipment.version == 2


async def test_risk_signals_drive_risk(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    result = await apply(ws, shipment.id, RiskSignalsUpdated(open_blocking_discrepancies=3))
    assert result.shipment.risk_level == "blocking"
    assert result.shipment.risk_reasons[0].message == "3 blocking document mismatch(es) open"
    result = await apply(
        ws, shipment.id, RiskSignalsUpdated(open_blocking_discrepancies=0, payment_overdue=True)
    )
    assert [r.code for r in result.shipment.risk_reasons] == ["payment_overdue"]


async def test_risk_refresh_notices_time_passing(ws: Workspace) -> None:
    now = clock.now()
    shipment = await create_shipment(ws, etd=now + timedelta(days=8))
    assert shipment.risk_level == "on_track"
    with clock.frozen_at(now + timedelta(days=2)):
        result = await apply(ws, shipment.id, RiskRefreshRequested())
    assert result.changed
    assert result.shipment.risk_level == "watch"
    assert result.shipment.version == 2
    events = await _count(
        ws,
        "SELECT count(*) FROM domain_events WHERE subject_id = :id"
        " AND type = 'shipment.risk_changed'",
        id=shipment.id,
    )
    assert events == 1


async def test_unknown_or_deleted_shipment_is_not_found(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET archived_at = now() WHERE id = :id"), {"id": shipment.id}
        )
    with pytest.raises(NotFoundError):
        await apply(ws, shipment.id, RiskRefreshRequested())


async def test_closed_shipments_accept_only_signals(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    await apply(
        ws, shipment.id, TransitionRequested(track=Track.SHIPMENT, to="cancelled", reason="x")
    )
    with pytest.raises(ConflictError):
        await apply(ws, shipment.id, TaskAdded(task=TaskCreate(title="x")))
    result = await apply(ws, shipment.id, RiskSignalsUpdated(payment_overdue=True))
    assert result.changed
    assert result.shipment.risk_level == "on_track"  # terminal shipments carry no risk

    # Facts still reported (late payment, a document) change nothing on a closed shipment.
    late = await apply(ws, shipment.id, TracksRefreshRequested())
    assert not late.changed


async def test_derived_moves_ride_on_the_proposal_and_record_history(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    sid = shipment.id
    now = clock.now()
    line = ShipmentLineCreate.model_validate(
        {"description": "Synthetic", "quantity": "1", "quantity_unit": "KGM"}
    )
    await apply(ws, sid, LineAdded(line=line))
    result = await apply(
        ws,
        sid,
        MilestoneRecorded(
            milestone=MilestoneRecord(
                code=MilestoneCode.STUFFED, actual_at=now - timedelta(hours=1)
            )
        ),
    )
    assert result.shipment.tracks.ops.state is OpsState.CARGO_READY
    assert result.shipment.phase.value == "pre_shipment"
    assert result.shipment.version == 3  # one proposal, one version, derived move included
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        row = (
            await s.execute(
                text(
                    "SELECT track, from_state, to_state, source, evidence, proposal, actor_type"
                    " FROM shipment_track_changes WHERE shipment_id = :id"
                ),
                {"id": sid},
            )
        ).one()
        event = (
            await s.execute(
                text(
                    "SELECT payload FROM domain_events WHERE subject_id = :id"
                    " AND type = 'shipment.milestone_recorded'"
                ),
                {"id": sid},
            )
        ).scalar_one()
    assert tuple(row) == (
        "ops",
        "planning",
        "cargo_ready",
        "derived",
        ["milestone:STUFFED"],
        "milestone_recorded",
        "system",
    )
    assert event["track_changes"][0]["to"] == "cargo_ready"


async def test_tracks_refresh_without_new_facts_writes_nothing(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    result = await apply(ws, shipment.id, TracksRefreshRequested())
    assert not result.changed
    assert result.shipment.version == 1
    count = await _count(
        ws,
        "SELECT count(*) FROM domain_events WHERE subject_id = :id",
        id=shipment.id,
    )
    assert count == 1  # shipment.created only
