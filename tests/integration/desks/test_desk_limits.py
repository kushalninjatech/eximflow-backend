"""Desk limits on the real database (ADR 0211): at most `max_turns_per_day` turns per case per
UTC day (two here), one `skipped` turn when the cap is hit, and the next look tomorrow."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.ai.desks.runtime import DeskRuntime, DeskRuntimeSettings
from app.core import clock
from app.core.desk_constants import TurnStatus, TurnTrigger
from tests.desk_support import ProbeDesk, one_task
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system, turns_of, wakes
from tests.integration.shipments.helpers import create_shipment


@pytest.fixture
def settings() -> DeskRuntimeSettings:
    return DeskRuntimeSettings(max_turns_per_day=2)


async def test_the_daily_cap_skips_once_and_looks_again_tomorrow(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = one_task()
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    case_id = case.id
    statuses = [
        (await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)).status
        for _ in range(4)
    ]
    assert statuses == [
        TurnStatus.COMPLETED,
        TurnStatus.COMPLETED,
        TurnStatus.SKIPPED,
        TurnStatus.SKIPPED,
    ]
    turns = await turns_of(ws, case_id)
    assert [(t.status, t.status_reason) for t in turns] == [
        ("completed", None),
        ("completed", None),
        ("skipped", "daily_cap"),
    ]
    tomorrow = clock.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    assert [w.due_at for w in await wakes(ws, case_id)] == [tomorrow]
