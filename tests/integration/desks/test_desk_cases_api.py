"""`/desk-cases` over HTTP (screens AI-10, AI-11; ADR 0211): reading cases and turns, pausing,
resuming and waking, with permissions, versions, 404s and tenant isolation."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from app.ai.desks.runtime import DeskRuntime
from app.core.constants import Role
from app.core.desk_constants import TurnTrigger
from app.db.session import tenant_session
from app.models.audit import AuditLog
from app.models.desk import DeskCase
from tests.desk_support import ProbeDesk, one_task
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system, wakes
from tests.integration.shipments.helpers import create_shipment

URL = "/api/v1/desk-cases"


async def with_turn(ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk) -> tuple[str, str]:
    probe.plan = one_task()
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    await runtime.run_turn(system(ws), case.id, trigger=TurnTrigger.TIMER)
    return str(shipment.id), str(case.id)


async def test_list_and_get_a_case_with_its_next_steps(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    shipment_id, case_id = await with_turn(ws, runtime, probe)
    r = await client.get(
        URL, params={"subject_type": "shipment", "subject_id": shipment_id}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    [item] = r.json()["items"]
    assert item["id"] == case_id
    assert (item["desk"], item["desk_name"]) == ("logistics", "Logistics desk")
    assert (item["status"], item["status_label"]) == ("active", "Working")
    assert item["ai_enabled"] is True
    assert item["turn_count"] == 1
    assert item["last_turn_status"] == "completed"
    assert [i["key"] for i in item["open_items"]] == ["booking"]
    assert item["open_items"][0]["provenance_label"] == "Worked out from your records"
    shipment_ref = (
        await client.get(f"/api/v1/shipments/{shipment_id}", headers=ws.headers())
    ).json()["ref"]
    assert item["links"] == [
        {
            "subject_type": "shipment",
            "subject_id": shipment_id,
            "role": "subject",
            "ref": shipment_ref,
            "label": None,
        }
    ]
    assert item["budget_usd_month"] == "0.5000"
    r = await client.get(f"{URL}/{case_id}", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["ETag"] == f'W/"{r.json()["version"]}"'
    assert (await client.get(URL, params={"desk": "sales"}, headers=ws.headers())).json()[
        "items"
    ] == []
    assert (await client.get(URL, params={"status": "paused"}, headers=ws.headers())).json()[
        "items"
    ] == []


async def test_turns_show_the_plan_the_choice_and_what_happened(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    await runtime.run_turn(system(ws), uuid.UUID(case_id), trigger=TurnTrigger.PERSON)
    r = await client.get(f"{URL}/{case_id}/turns", params={"limit": 1}, headers=ws.headers())
    assert r.status_code == 200, r.text
    page = r.json()
    [latest] = page["items"]
    assert latest["seq"] == 2
    assert latest["trigger"] == "person"
    assert latest["trigger_label"] == "Asked by a person"
    assert page["next_cursor"]
    r = await client.get(
        f"{URL}/{case_id}/turns", params={"cursor": page["next_cursor"]}, headers=ws.headers()
    )
    [first] = r.json()["items"]
    assert first["seq"] == 1
    assert first["status"] == "completed"
    assert first["selection"]["source"] == "default"
    assert first["selection"]["note_label"] is None
    [candidate] = first["candidates"]
    assert candidate["kind"] == "submit_command"
    assert candidate["data"]["command"] == "shipment.task_add"
    [result] = first["results"]
    assert (result["outcome"], result["outcome_label"]) == ("done", "Done")
    assert result["ref"]
    assert len(first["snapshot_hash"]) == 64


async def test_pause_and_resume(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    version = (await client.get(f"{URL}/{case_id}", headers=ws.headers())).json()["version"]
    stale = await client.post(
        f"{URL}/{case_id}/pause", json={}, headers={**ws.headers(), "If-Match": 'W/"999"'}
    )
    assert stale.status_code == 412
    r = await client.post(
        f"{URL}/{case_id}/pause",
        json={"reason": "Buyer asked us to hold"},
        headers={**ws.headers(), "If-Match": f'W/"{version}"'},
    )
    assert r.status_code == 200, r.text
    paused = r.json()
    assert (paused["status"], paused["pause_reason"]) == ("paused", "Buyer asked us to hold")
    assert paused["paused_by"] is not None
    assert paused["next_wake_at"] is None
    assert await wakes(ws, uuid.UUID(case_id)) == []
    again = await client.post(f"{URL}/{case_id}/pause", json={}, headers=ws.headers())
    assert (again.status_code, again.json()["details"]["code"]) == (409, "desk_case_paused")
    woke = await client.post(f"{URL}/{case_id}/wake", headers=ws.headers())
    assert (woke.status_code, woke.json()["details"]["code"]) == (409, "desk_case_paused")
    outcome = await runtime.run_turn(system(ws), uuid.UUID(case_id), trigger=TurnTrigger.TIMER)
    assert outcome.reason == "paused"

    r = await client.post(f"{URL}/{case_id}/resume", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert r.json()["paused_at"] is None
    assert len(await wakes(ws, uuid.UUID(case_id))) == 1
    not_paused = await client.post(f"{URL}/{case_id}/resume", headers=ws.headers())
    assert (not_paused.status_code, not_paused.json()["details"]["code"]) == (
        409,
        "desk_case_not_paused",
    )
    async with tenant_session(system(ws), ws.sessions) as s:
        summaries = list(
            (
                await s.execute(
                    select(AuditLog.summary)
                    .where(AuditLog.subject_id == uuid.UUID(case_id))
                    .order_by(AuditLog.created_at)
                )
            ).scalars()
        )
    assert summaries[-2:] == ["Logistics desk paused", "Logistics desk resumed"]


async def test_wake_asks_for_a_turn_now(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    r = await client.post(f"{URL}/{case_id}/wake", headers=ws.headers())
    assert r.status_code == 202, r.text
    assert r.json()["case_id"] == case_id
    [wake] = await wakes(ws, uuid.UUID(case_id))
    assert wake.payload["trigger"] == "person"


async def test_reading_needs_the_record_kinds_permission(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    # A case on an invoice: operations can't read invoices (finance:read).
    invoice_case = DeskCase(
        id=uuid.uuid4(),
        tenant_id=ws.tenant_id,
        desk="collections",
        subject_type="invoice",
        subject_id=uuid.uuid4(),
        status="active",
        open_items=[],
        version=1,
    )
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(invoice_case)
    ops = await ws.add_member(Role.OPERATIONS)
    listed = (await client.get(URL, headers=ops)).json()["items"]
    assert [c["id"] for c in listed] == [case_id]
    assert (await client.get(f"{URL}/{invoice_case.id}", headers=ops)).status_code == 403
    assert (
        await client.get(URL, params={"subject_type": "invoice"}, headers=ops)
    ).status_code == 403
    owner_sees = {c["id"] for c in (await client.get(URL, headers=ws.headers())).json()["items"]}
    assert owner_sees == {case_id, str(invoice_case.id)}
    # The collections desk isn't registered here: its case reads as switched off.
    invoice = (await client.get(f"{URL}/{invoice_case.id}", headers=ws.headers())).json()
    assert invoice["ai_enabled"] is False
    r = await client.post(f"{URL}/{invoice_case.id}/wake", headers=ws.headers())
    assert (r.status_code, r.json()["details"]["code"]) == (409, "desk_unavailable")


async def test_steering_needs_the_record_kinds_write_permission(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{case_id}", headers=viewer)).status_code == 200
    for action in ("pause", "resume", "wake"):
        r = await client.post(f"{URL}/{case_id}/{action}", json={}, headers=viewer)
        assert r.status_code == 403, action
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.post(f"{URL}/{case_id}/wake", headers=ops)).status_code == 202


async def test_unknown_and_other_workspaces_cases_are_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
) -> None:
    _, case_id = await with_turn(ws, runtime, probe)
    assert (await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404
    for method, path in (
        ("GET", f"{URL}/{case_id}"),
        ("GET", f"{URL}/{case_id}/turns"),
        ("POST", f"{URL}/{case_id}/pause"),
        ("POST", f"{URL}/{case_id}/resume"),
        ("POST", f"{URL}/{case_id}/wake"),
    ):
        r = await client.request(
            method, path, json={} if method == "POST" else None, headers=other_ws.headers()
        )
        assert r.status_code == 404, (method, path, r.text)
    assert (await client.get(URL, headers=other_ws.headers())).json()["items"] == []


async def test_bad_input_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (await client.get(URL, params={"desk": "nope"}, headers=ws.headers())).status_code == 422
    assert (await client.get(URL, params={"limit": 0}, headers=ws.headers())).status_code == 422
    assert (await client.get(f"{URL}/not-a-uuid", headers=ws.headers())).status_code == 422
    r = await client.post(
        f"{URL}/{uuid.uuid4()}/pause", json={"reason": "x" * 501}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert (await client.get(URL)).status_code == 401
