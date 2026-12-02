"""Handoffs between desks (ADR 0210 §4.3, ADR 0211): a desk hands a record to another desk
through the `desk.handoff` command; the event opens or wakes only the named desk's case, with the
trigger `handoff`. Desks never talk to each other through a model."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest

from app.ai.desks.candidates import CandidateType, OpenItem, submit_command
from app.ai.desks.registry import desks
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.selection import ModelDeskSelector
from app.ai.desks.snapshot import Snapshot
from app.ai.router.router import ModelRouter
from app.clients.queue.fake import FakeTaskQueue
from app.core.ai_features import AIFeature
from app.core.desk_constants import CandidateOutcome, DeskKey, TurnStatus, TurnTrigger
from app.db.session import tenant_session
from app.repositories.desk import DeskRepositories
from app.services.desk_events import install
from app.services.timer_handlers import TimerHandlerRegistry
from tests.ai_switches import turn_off
from tests.desk_support import SHIPMENT_COMMANDS, ProbeDesk
from tests.integration.conftest import Workspace
from tests.integration.desks.support import fire_wakes, system, wakes
from tests.integration.shipments.helpers import create_shipment


def hand_to(desk: DeskKey):  # type: ignore[no-untyped-def]
    def plan(snapshot: Snapshot, now: datetime) -> tuple[list[OpenItem], list[CandidateType]]:
        item = OpenItem(key="bl_issued", title="BL issued: the bank set is next")
        return [item], [
            submit_command(
                item,
                command="desk.handoff",
                args={
                    "subject_type": "shipment",
                    "subject_id": str(snapshot.subject_id),
                    "to_desk": desk.value,
                    "reason": "bl_issued",
                },
                label=f"Hand over to the {desk.value} desk",
            )
        ]

    return plan


class DocumentationProbe(ProbeDesk):
    key = DeskKey.DOCUMENTATION
    opens_on = frozenset()
    wakes_on = frozenset()


@pytest.fixture
def pair() -> Iterator[tuple[ProbeDesk, ProbeDesk]]:
    logistics = ProbeDesk(
        hand_to(DeskKey.DOCUMENTATION), commands=SHIPMENT_COMMANDS | {"desk.handoff"}
    )
    documentation = DocumentationProbe()
    with desks.override(logistics, documentation):
        install(desks)
        yield logistics, documentation
    install(desks)


async def test_a_handoff_opens_the_other_desks_case_and_wakes_it(
    ws: Workspace,
    pair: tuple[ProbeDesk, ProbeDesk],
    router: ModelRouter,
    queue: FakeTaskQueue,
    timers: TimerHandlerRegistry,
) -> None:
    runtime = DeskRuntime(
        ws.sessions, registry=desks, selector=ModelDeskSelector(router), queue=queue
    )
    shipment = await create_shipment(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        repos = DeskRepositories.on(s)
        logistics = await repos.cases.for_record("logistics", "shipment", shipment.id)
        assert logistics is not None
        assert await repos.cases.for_record("documentation", "shipment", shipment.id) is None
    outcome = await runtime.run_turn(system(ws), logistics.id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    assert outcome.results[0]["outcome"] == CandidateOutcome.DONE.value
    async with tenant_session(system(ws), ws.sessions) as s:
        documentation = await DeskRepositories.on(s).cases.for_record(
            "documentation", "shipment", shipment.id
        )
    assert documentation is not None
    [wake] = await wakes(ws, documentation.id)
    assert wake.payload["trigger"] == "handoff"
    assert wake.payload["from_desk"] == "logistics"
    # The handing desk's own case isn't woken by its own handoff.
    assert len(await wakes(ws, logistics.id)) == 1  # its opening wake only
    await fire_wakes(ws, timers)
    triggers = {t.payload["case_id"]: t.payload["trigger"] for t in queue.enqueued}
    assert triggers[str(documentation.id)] == "handoff"


async def test_a_desk_cant_hand_work_to_itself(
    ws: Workspace,
    pair: tuple[ProbeDesk, ProbeDesk],
    router: ModelRouter,
    queue: FakeTaskQueue,
) -> None:
    logistics_desk, _ = pair
    logistics_desk.plan = hand_to(DeskKey.LOGISTICS)
    runtime = DeskRuntime(
        ws.sessions, registry=desks, selector=ModelDeskSelector(router), queue=queue
    )
    shipment = await create_shipment(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        case = await DeskRepositories.on(s).cases.for_record("logistics", "shipment", shipment.id)
    assert case is not None
    outcome = await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)
    [result] = outcome.results
    assert (result["outcome"], result["detail"]) == ("failed", "handoff_to_itself")


async def test_a_handoff_to_a_desk_that_is_off_does_nothing(
    ws: Workspace,
    pair: tuple[ProbeDesk, ProbeDesk],
    router: ModelRouter,
    queue: FakeTaskQueue,
) -> None:
    _, documentation = pair
    # The documentation desk has its own switch (AG2 adds desk keys; here: Document check).
    documentation.feature = AIFeature.DOCUMENT_CHECK
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.DOCUMENT_CHECK)
    runtime = DeskRuntime(
        ws.sessions, registry=desks, selector=ModelDeskSelector(router), queue=queue
    )
    shipment = await create_shipment(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        case = await DeskRepositories.on(s).cases.for_record("logistics", "shipment", shipment.id)
    assert case is not None
    await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)
    async with tenant_session(system(ws), ws.sessions) as s:
        assert (
            await DeskRepositories.on(s).cases.for_record("documentation", "shipment", shipment.id)
            is None
        )
