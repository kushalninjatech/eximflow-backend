"""The desk runtime with AI off (ADR 0211, plan AG1.1 "AI off"; hard rule 12).

With the desk's switch off: creating a shipment opens no case, waking a case is 409
`ai_feature_disabled`, cases opened earlier stay readable, no timer or event starts a turn, and no
model is called. The C2 exit flow (every step by hand, AI off) passes unchanged with the desk
registered.
"""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import func, select

from app.ai.desks.runtime import DeskRuntime
from app.clients.llm.fake import FakeLLMProvider
from app.clients.queue.fake import FakeTaskQueue
from app.core.desk_constants import TurnTrigger
from app.db.session import tenant_session
from app.models.desk import DeskCase
from app.schemas.shipment import ShipmentUpdate
from app.services.shipments.proposals import DetailsUpdated
from app.services.timer_handlers import TimerHandlerRegistry
from tests.desk_support import PROBE_TASK, ProbeDesk, choose
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, fire_wakes, system, turns_of, wakes
from tests.integration.e2e.test_c2_shipment_execution import (
    test_fcl_shipment_booked_stuffed_and_sailed_by_hand as c2_exit_flow,
)
from tests.integration.shipments.conftest import make_party, shipment_body
from tests.integration.shipments.helpers import apply, create_shipment

API = "/api/v1"


async def switch(client: httpx.AsyncClient, ws: Workspace, key: str, *, on: bool) -> None:
    r = await client.put(f"{API}/ai/features/{key}", json={"enabled": on}, headers=ws.headers())
    assert r.status_code == 200, r.text


async def cases_in(ws: Workspace) -> int:
    async with tenant_session(system(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(DeskCase))).scalar_one())


async def test_creating_a_shipment_opens_no_case_while_the_desk_is_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    registered: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    await switch(client, ws, "live_tracking", on=False)
    customer = await make_party(client, ws)
    r = await client.post(f"{API}/shipments", json=shipment_body(customer), headers=ws.headers())
    assert r.status_code == 201, r.text
    assert await case_of(ws, uuid.UUID(r.json()["id"])) is None
    assert await cases_in(ws) == 0
    # The manual path is unchanged: the shipment is there and editable by hand.
    shipment = r.json()
    r = await client.patch(
        f"{API}/shipments/{shipment['id']}",
        json={"notes": "Typed by a person"},
        headers={**ws.headers(), "If-Match": f'W/"{shipment["version"]}"'},
    )
    assert r.status_code == 200, r.text
    assert fake_llm.calls == []
    # Switched back on, the next shipment opens its case.
    await switch(client, ws, "live_tracking", on=True)
    r = await client.post(f"{API}/shipments", json=shipment_body(customer), headers=ws.headers())
    assert await case_of(ws, uuid.UUID(r.json()["id"])) is not None


async def test_with_ai_off_a_case_stays_readable_and_wake_is_409(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    registered: ProbeDesk,
    fake_llm: FakeLLMProvider,
    timers: TimerHandlerRegistry,
    queue: FakeTaskQueue,
) -> None:
    fake_llm.push(PROBE_TASK, choose("plan A"))
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)
    calls_before = len(fake_llm.calls)
    await switch(client, ws, "live_tracking", on=False)

    r = await client.post(f"{API}/desk-cases/{case.id}/wake", headers=ws.headers())
    assert r.status_code == 409, r.text
    details = r.json()["details"]
    assert (details["code"], details["feature"]) == ("ai_feature_disabled", "live_tracking")

    # Cases opened earlier stay readable, and say the desk is off.
    got = await client.get(f"{API}/desk-cases/{case.id}", headers=ws.headers())
    assert got.status_code == 200
    assert got.json()["ai_enabled"] is False
    turns = await client.get(f"{API}/desk-cases/{case.id}/turns", headers=ws.headers())
    assert turns.status_code == 200
    assert len(turns.json()["items"]) == 1
    listed = await client.get(
        f"{API}/desk-cases", params={"subject_id": str(shipment.id)}, headers=ws.headers()
    )
    assert [c["id"] for c in listed.json()["items"]] == [str(case.id)]
    # A person can still pause and resume it (steering is not AI).
    assert (
        await client.post(f"{API}/desk-cases/{case.id}/pause", json={}, headers=ws.headers())
    ).status_code == 200
    assert (
        await client.post(f"{API}/desk-cases/{case.id}/resume", headers=ws.headers())
    ).status_code == 200

    # No timer, event or direct call starts a turn.
    await apply(ws, shipment.id, DetailsUpdated(changes=ShipmentUpdate(notes="by hand")))
    await fire_wakes(ws, timers)
    assert queue.enqueued == []
    outcome = await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.PERSON)
    assert (outcome.turn_id, outcome.reason) == (None, "feature_off")
    assert len(await turns_of(ws, case.id)) == 1
    assert len(fake_llm.calls) == calls_before


async def test_ai_off_for_the_workspace_also_stops_desks(
    client: httpx.AsyncClient,
    ws: Workspace,
    registered: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    await switch(client, ws, "all", on=False)
    shipment = await create_shipment(ws)
    assert await case_of(ws, shipment.id) is None
    assert fake_llm.calls == []


async def test_the_c2_exit_flow_passes_unchanged_with_the_desk_registered(
    client: httpx.AsyncClient,
    ws: Workspace,
    registered: ProbeDesk,
    fake_llm: FakeLLMProvider,
    timers: TimerHandlerRegistry,
    queue: FakeTaskQueue,
) -> None:
    await c2_exit_flow(client, ws)
    assert await cases_in(ws) == 0
    report = await fire_wakes(ws, timers)
    assert report.fired == 0
    assert queue.enqueued == []
    assert fake_llm.calls == []


async def test_turning_the_desk_off_leaves_pending_wakes_harmless(
    client: httpx.AsyncClient,
    ws: Workspace,
    registered: ProbeDesk,
    timers: TimerHandlerRegistry,
    queue: FakeTaskQueue,
    fake_llm: FakeLLMProvider,
) -> None:
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    assert len(await wakes(ws, case.id)) == 1
    await switch(client, ws, "live_tracking", on=False)
    report = await fire_wakes(ws, timers)
    assert report.fired == 1  # spent, and nothing queued
    assert queue.enqueued == []
    assert fake_llm.calls == []
