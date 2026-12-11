"""Apply a playbook to a shipment over HTTP (TSK-04, ADR 0390): tasks with due dates computed in the
workspace time zone, dedupe on re-apply, anchors not known yet, assignee resolution, the closed
shipment and archived playbook errors, tenant isolation and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select, text, update

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog
from app.models.tenant import Tenant
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx, rows
from tests.integration.payments.support import API, if_match, ok
from tests.integration.playbooks.test_playbooks_api import URL as PLAYBOOKS
from tests.integration.playbooks.test_playbooks_api import add, playbook, step, user_id
from tests.integration.shipments.conftest import (
    URL as SHIPMENTS,
)
from tests.integration.shipments.conftest import (
    add_booking,
    make_shipment,
    transition,
)

VGM = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
SI = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
CY = datetime(2026, 12, 14, 8, 0, tzinfo=UTC)
ETD = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def apply_url(shipment_id: str, playbook_id: str) -> str:
    return f"{SHIPMENTS}/{shipment_id}/playbooks/{playbook_id}/apply"


def three_steps() -> dict[str, Any]:
    return playbook(
        steps=[
            step("Submit VGM"),
            step("Send SI", anchor="si_cutoff", offset_days=-1, assignee=None, priority="normal"),
            step("Gate in", anchor="cy_cutoff", offset_days=0, at_hour=9, assignee=None),
        ]
    )


async def set_zone(ws: Workspace, zone: str) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(update(Tenant).where(Tenant.id == ws.tenant_id).values(timezone=zone))


async def set_booking_dates(ws: Workspace, shipment_id: str, **cols: datetime | None) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text(f"UPDATE bookings SET {sets} WHERE shipment_id = :sid AND is_current"),
            {"sid": uuid.UUID(shipment_id), **cols},
        )


async def booked(client: httpx.AsyncClient, ws: Workspace, **shipment: Any) -> dict[str, Any]:
    """A shipment whose current booking has the three cut-offs and an ETD."""
    made = await make_shipment(client, ws, **shipment)
    await add_booking(client, ws, made["id"])
    await set_booking_dates(
        ws, made["id"], si_cutoff=SI, vgm_cutoff=VGM, cy_cutoff=CY, etd=ETD, confirmed_at=None
    )
    return made


async def post(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    pid: str,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(apply_url(sid, pid), headers=headers or ws.headers())


# ---------------------------------------------------------------- AC1


async def test_ac1_creates_tasks(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await booked(client, ws, owner_user_id=str(ws.owner_id))
    pb = await add(client, ws.headers(), three_steps())
    result = ok(await post(client, ws, shipment["id"], pb["id"]))
    assert result["skipped"] == []
    created = result["created"]
    assert [t["title"] for t in created] == ["Submit VGM", "Send SI", "Gate in"]
    assert {t["source"] for t in created} == {"playbook"}
    assert {t["subject_type"] for t in created} == {"shipment"}
    assert {t["subject_id"] for t in created} == {shipment["id"]}
    vgm = created[0]
    assert vgm["priority"] == "high"
    assert [i["label"] for i in vgm["checklist"]] == ["Weighbridge slip", "Sign VGM"]
    assert created[1]["priority"] == "normal"

    # The same tasks show on the shipment's task list, like tasks made by hand.
    listed = ok(
        await client.get(
            f"{API}/tasks?subject_type=shipment&subject_id={shipment['id']}", headers=ws.headers()
        )
    )
    assert {t["id"] for t in listed["items"]} == {t["id"] for t in created}

    async with tenant_session(ctx(ws), ws.sessions) as s:
        audit = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_type == "shipment",
                        AuditLog.subject_id == uuid.UUID(shipment["id"]),
                        AuditLog.summary.like("Applied playbook%"),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(audit) == 1
    assert "FCL export, sea" in (audit[0].summary or "")
    assert "3 tasks added" in (audit[0].summary or "")


async def test_ac1_idempotency_key_replays_the_first_response(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    headers = {**ws.headers(), "Idempotency-Key": "apply-1"}
    first = ok(await post(client, ws, shipment["id"], pb["id"], headers))
    again = ok(await post(client, ws, shipment["id"], pb["id"], headers))
    assert again == first
    assert len(first["created"]) == 3


# ---------------------------------------------------------------- AC2


async def test_ac2_due_in_workspace_zone(client: httpx.AsyncClient, ws: Workspace) -> None:
    await set_zone(ws, "Asia/Kolkata")
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    created = ok(await post(client, ws, shipment["id"], pb["id"]))["created"]
    due = {t["title"]: t["due_at"] for t in created}
    # VGM 2026-12-10T05:00Z, -1 day at 10:00 IST.
    assert datetime.fromisoformat(due["Submit VGM"]) == datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
    # SI 2026-12-12T08:00Z = 13:30 IST, -1 day at 10:00 IST.
    assert datetime.fromisoformat(due["Send SI"]) == datetime(2026, 12, 11, 4, 30, tzinfo=UTC)
    # CY 2026-12-14T08:00Z, same local day at 09:00 IST.
    assert datetime.fromisoformat(due["Gate in"]) == datetime(2026, 12, 14, 3, 30, tzinfo=UTC)


async def test_ac2_a_due_date_in_the_past_is_still_created_and_overdue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await booked(client, ws)
    await set_booking_dates(ws, shipment["id"], vgm_cutoff=datetime(2020, 1, 10, tzinfo=UTC))
    pb = await add(client, ws.headers(), three_steps())
    created = ok(await post(client, ws, shipment["id"], pb["id"]))["created"]
    assert created[0]["overdue"] is True


# ---------------------------------------------------------------- AC3


async def test_ac3_reapply_skips(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    first = ok(await post(client, ws, shipment["id"], pb["id"]))
    again = ok(await post(client, ws, shipment["id"], pb["id"]))
    assert again["created"] == []
    assert {(s["step_id"], s["reason"]) for s in again["skipped"]} == {
        (st["id"], "already_applied") for st in pb["steps"]
    }
    count = await rows(
        ws, "SELECT id FROM tasks WHERE shipment_id = :s", s=uuid.UUID(shipment["id"])
    )
    assert len(count) == len(first["created"]) == 3


# ---------------------------------------------------------------- AC4


async def test_ac4_anchor_unknown_then_later(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await booked(client, ws)
    await set_booking_dates(ws, shipment["id"], vgm_cutoff=None)
    pb = await add(client, ws.headers(), three_steps())
    first = ok(await post(client, ws, shipment["id"], pb["id"]))
    assert [t["title"] for t in first["created"]] == ["Send SI", "Gate in"]
    assert first["skipped"] == [{"step_id": pb["steps"][0]["id"], "reason": "anchor_unknown"}]

    await set_booking_dates(ws, shipment["id"], vgm_cutoff=VGM)
    second = ok(await post(client, ws, shipment["id"], pb["id"]))
    assert [t["title"] for t in second["created"]] == ["Submit VGM"]
    assert {s["reason"] for s in second["skipped"]} == {"already_applied"}


async def test_ac4_no_booking_and_the_delivered_anchor(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await make_shipment(client, ws)
    body = playbook(
        steps=[
            step("Chase the booking", anchor="booking_confirmed", assignee=None),
            step("Check delivery", anchor="delivered", offset_days=2, assignee=None),
            step("Ship date", anchor="etd", offset_days=-1, assignee=None),
        ]
    )
    pb = await add(client, ws.headers(), body)
    result = ok(await post(client, ws, shipment["id"], pb["id"]))
    assert result["created"] == []
    assert {s["reason"] for s in result["skipped"]} == {"anchor_unknown"}
    assert len(result["skipped"]) == 3


async def test_ac4_etd_falls_back_to_the_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await make_shipment(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET etd = :e WHERE id = :i"),
            {"e": ETD, "i": uuid.UUID(shipment["id"])},
        )
    pb = await add(
        client, ws.headers(), playbook(steps=[step("Ship date", anchor="etd", assignee=None)])
    )
    created = ok(await post(client, ws, shipment["id"], pb["id"]))["created"]
    assert datetime.fromisoformat(created[0]["due_at"]) == datetime(2026, 12, 14, 10, tzinfo=UTC)


# ---------------------------------------------------------------- AC5


async def test_ac5_assignees(client: httpx.AsyncClient, ws: Workspace) -> None:
    former = await ws.add_member(Role.OPERATIONS)
    former_id = await user_id(client, former)
    active = await ws.add_member(Role.OPERATIONS)
    active_id = await user_id(client, active)
    shipment = await booked(client, ws, owner_user_id=str(ws.owner_id))
    body = playbook(
        steps=[
            step("Owner task", assignee="owner"),
            step("Former member task", anchor="si_cutoff", assignee=former_id),
            step("Active member task", anchor="cy_cutoff", assignee=active_id),
            step("Nobody task", anchor="etd", assignee=None),
        ]
    )
    pb = await add(client, ws.headers(), body)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE memberships SET status = 'disabled' WHERE user_id = :u"),
            {"u": uuid.UUID(former_id)},
        )
    created = ok(await post(client, ws, shipment["id"], pb["id"]))["created"]
    by_title = {t["title"]: t["assignee_user_id"] for t in created}
    assert by_title == {
        "Owner task": str(ws.owner_id),
        "Former member task": None,
        "Active member task": active_id,
        "Nobody task": None,
    }


async def test_ac5_owner_step_on_a_shipment_without_owner_is_unassigned(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), playbook(steps=[step("Owner task", assignee="owner")]))
    created = ok(await post(client, ws, shipment["id"], pb["id"]))["created"]
    assert created[0]["assignee_user_id"] is None


# ---------------------------------------------------------------- AC6


async def test_ac6_closed_shipment_and_archived_playbook(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pb = await add(client, ws.headers(), three_steps())
    shipment = await booked(client, ws)
    cancelled = await transition(client, ws, shipment["id"], "shipment", "cancelled", "Synthetic")
    assert cancelled.status_code == 200, cancelled.text
    r = await post(client, ws, shipment["id"], pb["id"])
    assert r.status_code == 409, r.text
    assert "shipment_closed" in r.text
    assert (
        await rows(ws, "SELECT id FROM tasks WHERE shipment_id = :s", s=uuid.UUID(shipment["id"]))
        == []
    )

    live = await booked(client, ws)
    gone = await add(client, ws.headers(), playbook("Archived one"))
    deleted = await client.delete(f"{PLAYBOOKS}/{gone['id']}", headers=if_match(ws.headers(), 1))
    assert deleted.status_code == 204
    r = await post(client, ws, live["id"], gone["id"])
    assert r.status_code == 404, r.text
    assert (
        await rows(ws, "SELECT id FROM tasks WHERE shipment_id = :s", s=uuid.UUID(live["id"])) == []
    )


async def test_ac6_unknown_ids_are_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    assert (await post(client, ws, shipment["id"], str(uuid.uuid4()))).status_code == 404
    assert (await post(client, ws, str(uuid.uuid4()), pb["id"])).status_code == 404


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    theirs_pb = await add(client, other_ws.headers(), three_steps())
    theirs_shipment = await booked(client, other_ws)
    # Another tenant's shipment, another tenant's playbook.
    assert (await post(client, other_ws, mine["id"], pb["id"])).status_code == 404
    assert (await post(client, ws, mine["id"], theirs_pb["id"])).status_code == 404
    assert (await post(client, ws, theirs_shipment["id"], pb["id"])).status_code == 404
    assert (
        await rows(ws, "SELECT id FROM tasks WHERE shipment_id = :s", s=uuid.UUID(mine["id"])) == []
    )
    assert (
        await rows(
            other_ws,
            "SELECT id FROM tasks WHERE shipment_id = :s",
            s=uuid.UUID(theirs_shipment["id"]),
        )
        == []
    )


# ---------------------------------------------------------------- AC8


async def test_ac8_permission(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await booked(client, ws)
    pb = await add(client, ws.headers(), three_steps())
    for role in (Role.FINANCE, Role.VIEWER):
        member = await ws.add_member(role)
        r = await post(client, ws, shipment["id"], pb["id"], member)
        assert r.status_code == 403, role
    assert (await client.post(apply_url(shipment["id"], pb["id"]))).status_code == 401
    assert (
        await rows(ws, "SELECT id FROM tasks WHERE shipment_id = :s", s=uuid.UUID(shipment["id"]))
        == []
    )
    # Operations holds trade:write.
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await post(client, ws, shipment["id"], pb["id"], ops)).status_code == 200
