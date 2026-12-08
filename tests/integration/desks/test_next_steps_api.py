"""Next steps on a record (screen AI-10; ADR 0211): the desks' deterministic open items. No model
call, no write, works with AI off; permissions per record kind and tenant isolation."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, text

from app.ai.desks.registry import desks
from app.ai.desks.runtime import DeskRuntime
from app.clients.llm.fake import FakeLLMProvider
from app.core import clock
from app.core.constants import Role
from app.core.desk_constants import TurnTrigger
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.approval import Approval
from app.models.desk import DeskCase, DeskTurn
from app.models.task import Task
from tests.desk_support import ProbeDesk, one_task, set_etd
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system
from tests.integration.intake.test_requirement_analysis import create_requirement
from tests.integration.payments.support import customer, receivable
from tests.integration.shipments.helpers import create_shipment

API = "/api/v1"
ETD = clock.now().replace(microsecond=0) + timedelta(days=10)
TABLES = (DeskCase, DeskTurn, Approval, Task, AIRun)


async def counts(ws: Workspace) -> list[int]:
    async with tenant_session(system(ws), ws.sessions) as s:
        return [
            int((await s.execute(select(func.count()).select_from(t))).scalar_one()) for t in TABLES
        ]


async def steps(
    client: httpx.AsyncClient, ws: Workspace, path: str, **params: str
) -> dict[str, Any]:
    r = await client.get(f"{API}/{path}/next-steps", params=params, headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_ac4_next_steps_deterministic_no_model_call(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    probe.plan = one_task("Check the booking")
    shipment = await create_shipment(ws)
    before = await counts(ws)
    path = f"shipments/{shipment.id}"
    for params in ({}, {"desk": "logistics"}):
        body = await steps(client, ws, path, **params)
        assert (body["subject_type"], body["subject_id"]) == ("shipment", str(shipment.id))
        [item] = body["items"]
        assert (item["key"], item["title"]) == ("booking", "Booking to check")
        assert (item["desk"], item["desk_name"]) == ("logistics", "Logistics desk")
        assert item["state"]
        assert item["state_label"]
    assert (await steps(client, ws, path, desk="sales"))["items"] == []
    assert fake_llm.calls == []
    assert await counts(ws) == before

    # A case whose turn proposed an approval: the item waits for a person.
    probe.plan = set_etd(ETD)
    case = await case_of(ws, shipment.id)
    assert case is not None
    await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)
    async with tenant_session(system(ws), ws.sessions) as s:
        approval = (
            await s.execute(select(Approval).where(Approval.desk_case_id == case.id))
        ).scalar_one()
    after_turn = await counts(ws)
    calls = len(fake_llm.calls)
    [item] = (await steps(client, ws, path))["items"]
    assert item["key"] == "etd"
    assert item["state"] == "waiting_for_you"
    assert item["approval_id"] == str(approval.id)
    assert len(fake_llm.calls) == calls
    assert await counts(ws) == after_turn


async def test_ac5_ai_off_checklist(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = one_task()
    shipment = await create_shipment(ws)
    path = f"shipments/{shipment.id}"
    on = await steps(client, ws, path)
    assert [i["key"] for i in on["items"]] == ["booking"]
    assert on["ai_planning"] is True

    r = await client.put(
        f"{API}/ai/features/live_tracking", json={"enabled": False}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    off = await steps(client, ws, path)
    assert [i["key"] for i in off["items"]] == ["booking"]
    assert off["ai_planning"] is False
    r = await client.put(
        f"{API}/ai/features/live_tracking", json={"enabled": True}, headers=ws.headers()
    )
    assert (await steps(client, ws, path))["ai_planning"] is True
    r = await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert r.status_code == 200, r.text
    everything_off = await steps(client, ws, path)
    assert [i["key"] for i in everything_off["items"]] == ["booking"]
    assert everything_off["ai_planning"] is False

    # No desk registered: an empty checklist on every record kind.
    owed = await receivable(client, ws)
    requirement = await create_requirement(client, ws, uuid.UUID(await customer(client, ws)))
    with desks.override():
        for record in (
            path,
            f"invoices/{owed.invoice['id']}",
            f"orders/requirements/{requirement}",
        ):
            body = await steps(client, ws, record)
            assert (body["items"], body["ai_planning"]) == ([], False)


async def test_ac6_tenant_and_permission(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    registered: ProbeDesk,
) -> None:
    mine = await create_shipment(ws)
    theirs = await create_shipment(other_ws)
    their_invoice = await receivable(client, other_ws)
    my_invoice = await receivable(client, ws)
    for path in (
        f"shipments/{uuid.uuid4()}",
        f"shipments/{theirs.id}",
        f"invoices/{uuid.uuid4()}",
        f"invoices/{their_invoice.invoice['id']}",
        f"orders/requirements/{uuid.uuid4()}",
    ):
        r = await client.get(f"{API}/{path}/next-steps", headers=ws.headers())
        assert r.status_code == 404, (path, r.text)
        assert r.json()["details"]["code"] == "not_found"

    # Tenant B's case never shows in tenant A's overview.
    rows = (await client.get(f"{API}/desks", headers=ws.headers())).json()
    assert rows[1]["open_cases"] == 1
    their_case = await case_of(other_ws, theirs.id)
    assert their_case is not None

    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.get(f"{API}/invoices/{my_invoice.invoice['id']}/next-steps", headers=ops)
    assert r.status_code == 403
    r = await client.get(f"{API}/shipments/{mine.id}/next-steps", headers=ops)
    assert r.status_code == 200, r.text


async def test_next_steps_on_an_archived_record_still_reads(
    client: httpx.AsyncClient, ws: Workspace, registered: ProbeDesk
) -> None:
    registered.plan = one_task()
    shipment = await create_shipment(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET archived_at = now() WHERE id = :id"), {"id": shipment.id}
        )
    body = await steps(client, ws, f"shipments/{shipment.id}")
    assert [i["key"] for i in body["items"]] == ["booking"]
