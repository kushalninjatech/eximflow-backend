"""Licence obligations over HTTP and the timer machinery (ADR 0376 amendment, #306): reminders before
the import validity and the export-obligation due date (one task and one notification each, once),
the status following export links, the closing application and closing, expiry when the due date
passes with the obligation open, links from filed customs declarations, `next_due`, tenant
isolation and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.constants import Role, TradeDirection
from app.core.customs_constants import CustomsDeclarationStatus
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.notification import Notification
from app.models.outbox import Timer
from app.models.task import Task
from app.repositories.unit_of_work import UnitOfWork
from app.services.licence_timers import handle_licence_timer
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import declaration, make_party, make_shipment, sb_body
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, customer, if_match, ok, shipment
from tests.integration.payments.test_licences_api import (
    create,
    export_line,
    link,
    refused,
)

LICENCES = f"{API}/licences"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _timers(ws: Workspace, licence_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.subject_id == uuid.UUID(licence_id)).order_by(Timer.due_at)
        return list((await s.execute(stmt)).scalars().all())


async def _pending(ws: Workspace, licence_id: str) -> dict[str, datetime]:
    return {
        t.dedupe_key or "": t.due_at for t in await _timers(ws, licence_id) if t.status == "pending"
    }


async def _tasks(ws: Workspace, licence_id: str) -> list[Task]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Task).where(Task.record_id == uuid.UUID(licence_id)).order_by(Task.created_at)
        return list((await s.execute(stmt)).scalars().all())


async def _notes(ws: Workspace, licence_id: str) -> list[Notification]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Notification).where(Notification.subject_id == uuid.UUID(licence_id))
        return list((await s.execute(stmt)).scalars().all())


async def _events(ws: Workspace, licence_id: str, type_: str) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(
            DomainEvent.subject_id == uuid.UUID(licence_id), DomainEvent.type == type_
        )
        return list((await s.execute(stmt)).scalars().all())


async def _fire(ws: Workspace, at: datetime) -> int:
    with clock.frozen_at(at):
        return (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)).fired


async def _get(client: httpx.AsyncClient, ws: Workspace, lic: dict[str, Any]) -> dict[str, Any]:
    return ok(await client.get(f"{LICENCES}/{lic['id']}", headers=ws.headers()))


async def _transition(
    client: httpx.AsyncClient,
    ws: Workspace,
    lic: dict[str, Any],
    to: str,
    reference: str = "EODC-APP-2028-0012",
    on: str = "2028-02-10",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{LICENCES}/{lic['id']}/transitions",
        json={"to": to, "reference": reference, "on": on},
        headers=if_match(headers or ws.headers(), lic["version"]),
    )


async def _from_declaration(
    client: httpx.AsyncClient,
    ws: Workspace,
    lic: dict[str, Any],
    declaration_id: str,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> httpx.Response:
    return await client.post(
        f"{LICENCES}/{lic['id']}/links/from-declaration",
        json={"customs_declaration_id": declaration_id, **body},
        headers=if_match(headers or ws.headers(), lic["version"]),
    )


async def _filed_export(
    client: httpx.AsyncClient, ws: Workspace, **overrides: Any
) -> dict[str, Any]:
    """A filed shipping bill with two lines worth 20000.25 and 25000.25 USD."""
    cust = await customer(client, ws)
    ship = await shipment(client, ws, cust, None)
    template = sb_body(ship["id"])["lines"][0]
    lines = [
        {**template, "description": "Synthetic resin, bags", "value": "20000.25"},
        {**template, "description": "Synthetic resin, drums", "value": "25000.25"},
    ]
    return await declaration(client, ws, ship["id"], lines=lines, **overrides)


# ---------------------------------------------------------------- AC1


async def test_ac1_obligation_reminders_fire_once_to_finance_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPERATIONS)
    # NOW is 2026-12-01: the obligation is due in 100 days (2027-03-11).
    lic = await create(client, ws, eo_due_on="2027-03-11", import_valid_until="2027-09-30")
    pending = await _pending(ws, lic["id"])
    prefix = f"licence:{lic['id']}"
    obligation = {k: v for k, v in pending.items() if ":obligation_due:" in k}
    assert obligation == {
        f"{prefix}:obligation_due:90": datetime(2026, 12, 11, tzinfo=UTC),
        f"{prefix}:obligation_due:30": datetime(2027, 2, 9, tzinfo=UTC),
        f"{prefix}:obligation_due:7": datetime(2027, 3, 4, tzinfo=UTC),
        f"{prefix}:obligation_due:after": datetime(2027, 3, 12, tzinfo=UTC),
    }
    imports = {k: v for k, v in pending.items() if ":import_validity:" in k}
    assert imports == {
        f"{prefix}:import_validity:30": datetime(2027, 8, 31, tzinfo=UTC),
        f"{prefix}:import_validity:7": datetime(2027, 9, 23, tzinfo=UTC),
        f"{prefix}:import_validity:after": datetime(2027, 10, 1, tzinfo=UTC),
    }
    timers = await _timers(ws, lic["id"])
    assert {t.kind for t in timers} == {"licence_import_validity", "licence_obligation_due"}

    assert await _fire(ws, datetime(2026, 12, 10, 23, 0, tzinfo=UTC)) == 0
    at90 = datetime(2026, 12, 11, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at90) == 1
    [task] = await _tasks(ws, lic["id"])
    assert (task.record_type, task.subject_type) == ("licence", "licence")
    assert task.assignee_user_id is None  # finance's task, not one person's
    assert lic["number"] in task.title
    assert "11 Mar 2027" in task.title
    assert "350,000.00" in (task.detail or "") or "350000" in (task.detail or "")
    [note] = await _notes(ws, lic["id"])  # the owner holds finance; operations isn't told
    assert note.kind == "expiry_reminder"
    assert "export obligation" in note.title
    assert "is due in 90 days" in note.title
    quiet = ok(await client.get(f"{API}/notifications", headers=ops))
    assert not any(n.get("subject_id") == lic["id"] for n in quiet["items"])
    [due] = await _events(ws, lic["id"], "licence.date_due")
    assert (due.payload["days_left"], due.payload["task_id"]) == (90, str(task.id))

    # Fired once: nothing more on another scan, and a redelivery adds nothing.
    assert await _fire(ws, at90) == 0
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timer = (
            await s.execute(select(Timer).where(Timer.dedupe_key == f"{prefix}:obligation_due:90"))
        ).scalar_one()
        job = TimerJob(
            id=timer.id,
            kind=timer.kind,
            subject_type=timer.subject_type,
            subject_id=timer.subject_id,
            due_at=timer.due_at,
            payload=dict(timer.payload),
            dedupe_key=timer.dedupe_key,
        )
        with clock.frozen_at(at90):
            await handle_licence_timer(ctx(ws), UnitOfWork(s), job)
    assert len(await _tasks(ws, lic["id"])) == 1
    assert len(await _notes(ws, lic["id"])) == 1
    assert len(await _events(ws, lic["id"], "licence.date_due")) == 1

    # The import validity reminds the same way, 30 days before.
    assert await _fire(ws, datetime(2027, 8, 31, 0, 5, tzinfo=UTC)) >= 1
    titles = [t.title for t in await _tasks(ws, lic["id"])]
    assert any("Imports under licence" in t for t in titles)


async def test_ac1_changed_dates_rearm_the_timers(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws, eo_due_on="2027-03-11", import_valid_until="2027-09-30")
    # The 90-day reminder fires, then the authority extends the due date.
    assert await _fire(ws, datetime(2026, 12, 11, 0, 5, tzinfo=UTC)) == 1
    lic = await _get(client, ws, lic)
    r = await client.patch(
        f"{LICENCES}/{lic['id']}",
        json={"eo_due_on": "2027-06-30"},
        headers=if_match(ws.headers(), lic["version"]),
    )
    ok(r)
    pending = await _pending(ws, lic["id"])
    prefix = f"licence:{lic['id']}"
    assert pending[f"{prefix}:obligation_due:90"] == datetime(2027, 4, 1, tzinfo=UTC)
    assert pending[f"{prefix}:obligation_due:7"] == datetime(2027, 6, 23, tzinfo=UTC)
    assert pending[f"{prefix}:obligation_due:after"] == datetime(2027, 7, 1, tzinfo=UTC)
    # The old reminder belonged to the old date; the new one fires for the new date.
    assert await _fire(ws, datetime(2027, 4, 1, 0, 5, tzinfo=UTC)) == 1
    assert len(await _tasks(ws, lic["id"])) == 2


# ---------------------------------------------------------------- AC2


async def test_ac2_export_links_fulfil_the_obligation_and_removing_one_reverts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, eo_required_value="350000.00")
    prefix = f"licence:{lic['id']}"
    assert f"{prefix}:obligation_due:30" in await _pending(ws, lic["id"])

    lic = ok(await link(client, ws, lic, **export_line("200000.00")), 201)
    assert lic["status"] == "active"
    lic = ok(
        await link(
            client, ws, lic, **export_line("150000.00", document_ref="SB-2468102", line_no=1)
        ),
        201,
    )
    assert (lic["status"], lic["status_label"]) == ("obligation_fulfilled", "Obligation fulfilled")
    assert lic["eo_fulfilled_value"] == "350000.0000"
    [fulfilled] = await _events(ws, lic["id"], "licence.obligation_fulfilled")
    assert fulfilled.payload["status"] == "obligation_fulfilled"
    assert "350000" not in str(fulfilled.payload)  # events carry no amounts
    pending = await _pending(ws, lic["id"])
    assert not [k for k in pending if ":obligation_due:" in k]
    assert f"{prefix}:import_validity:30" in pending  # imports may still be made

    # Removing a link reverts the status and re-arms the reminders.
    second = lic["links"][-1]["id"]
    r = await client.delete(
        f"{LICENCES}/{lic['id']}/links/{second}", headers=if_match(ws.headers(), lic["version"])
    )
    lic = ok(r)
    assert lic["status"] == "active"
    assert f"{prefix}:obligation_due:30" in await _pending(ws, lic["id"])


async def test_ac2_a_larger_required_value_reopens_the_obligation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, eo_required_value="1000.00")
    lic = ok(await link(client, ws, lic, **export_line("1000.00")), 201)
    assert lic["status"] == "obligation_fulfilled"
    r = await client.patch(
        f"{LICENCES}/{lic['id']}",
        json={"eo_required_value": "5000.00"},
        headers=if_match(ws.headers(), lic["version"]),
    )
    assert ok(r)["status"] == "active"


# ---------------------------------------------------------------- AC3


async def test_ac3_closure_applied_then_closed_cancel_all_timers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    assert await _pending(ws, lic["id"])
    # Out of order: closing needs the application first.
    r = await _transition(client, ws, lic, "closed")
    await refused(r, 409, "invalid_transition")

    r = await _transition(client, ws, lic, "closure_applied")
    applied = ok(r)
    assert r.headers["ETag"] == f'W/"{lic["version"] + 1}"'
    assert (applied["status"], applied["status_label"]) == ("closure_applied", "Closure applied")
    assert applied["eodc_ref"] == "EODC-APP-2028-0012"
    assert applied["closed_on"] == "2028-02-10"
    assert await _pending(ws, lic["id"]) == {}
    assert len(await _events(ws, lic["id"], "licence.closure_applied")) == 1
    # Applying twice is out of order too.
    await refused(
        await _transition(client, ws, applied, "closure_applied"), 409, "invalid_transition"
    )

    closed = ok(await _transition(client, ws, applied, "closed", "EODC-2028-77", "2028-03-15"))
    assert (closed["status"], closed["eodc_ref"], closed["closed_on"]) == (
        "closed",
        "EODC-2028-77",
        "2028-03-15",
    )
    assert len(await _events(ws, lic["id"], "licence.closed")) == 1
    await refused(await _transition(client, ws, closed, "closed"), 409, "invalid_transition")
    r = await client.patch(
        f"{LICENCES}/{lic['id']}",
        json={"notes": "x"},
        headers=if_match(ws.headers(), closed["version"]),
    )
    await refused(r, 409, "licence_closed")


async def test_ac3_transition_request_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws)
    url = f"{LICENCES}/{lic['id']}/transitions"
    body = {"to": "closure_applied", "reference": "EODC-1", "on": "2028-02-10"}
    assert (await client.post(url, json=body, headers=ws.headers())).status_code == 428
    stale = if_match(ws.headers(), lic["version"] + 5)
    assert (await client.post(url, json=body, headers=stale)).status_code == 412
    for bad in (
        {**body, "reference": ""},
        {**body, "to": "active"},
        {**body, "surprise": 1},
        {k: v for k, v in body.items() if k != "reference"},
    ):
        r = await client.post(url, json=bad, headers=if_match(ws.headers(), lic["version"]))
        assert r.status_code == 422, bad
    r = await client.post(
        url,
        json={**body, "on": "2020-01-01"},
        headers=if_match(ws.headers(), lic["version"]),
    )
    await refused(r, 422, "licence_on_date")
    missing = f"{LICENCES}/{uuid.uuid4()}/transitions"
    assert (
        await client.post(missing, json=body, headers=if_match(ws.headers(), 1))
    ).status_code == 404


# ---------------------------------------------------------------- AC4


async def test_ac4_due_date_passing_with_the_obligation_open_expires_the_licence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        import_valid_until="2026-12-15",
        eo_due_on="2026-12-20",
        eo_required_value="900.00",
    )
    assert await _fire(ws, datetime(2026, 12, 19, 23, 0, tzinfo=UTC)) >= 1
    assert (await _get(client, ws, lic))["status"] == "active"  # the day isn't over

    assert await _fire(ws, datetime(2026, 12, 21, 0, 5, tzinfo=UTC)) >= 1
    expired = await _get(client, ws, lic)
    assert (expired["status"], expired["status_label"]) == ("expired", "Expired")
    assert expired["next_due"] is None
    assert len(await _events(ws, lic["id"], "licence.expired")) == 1
    assert [t for t in await _tasks(ws, lic["id"]) if "expired" in t.title]
    assert any("expired" in n.title for n in await _notes(ws, lic["id"]))
    assert await _pending(ws, lic["id"]) == {}
    # Nothing more on another scan.
    assert await _fire(ws, datetime(2026, 12, 22, 0, 5, tzinfo=UTC)) == 0
    assert len(await _events(ws, lic["id"], "licence.expired")) == 1

    # The authority extends the due date: the licence is active again, with its timers.
    r = await client.patch(
        f"{LICENCES}/{lic['id']}",
        json={"eo_due_on": "2027-06-30"},
        headers=if_match(ws.headers(), expired["version"]),
    )
    assert ok(r)["status"] == "active"
    assert await _pending(ws, lic["id"])


async def test_ac4_a_fulfilled_licence_does_not_expire(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        import_valid_until="2026-12-15",
        eo_due_on="2026-12-20",
        eo_required_value="900.00",
    )
    lic = ok(await link(client, ws, lic, **export_line("900.00")), 201)
    assert lic["status"] == "obligation_fulfilled"
    await _fire(ws, datetime(2026, 12, 21, 0, 5, tzinfo=UTC))
    assert (await _get(client, ws, lic))["status"] == "obligation_fulfilled"
    assert await _events(ws, lic["id"], "licence.expired") == []


# ---------------------------------------------------------------- AC5


async def test_ac5_two_lines_of_a_final_export_declaration_become_two_links(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, currency="USD", eo_required_value="45000.50")
    sb = await _filed_export(client, ws)
    r = await _from_declaration(client, ws, lic, sb["id"])
    made = ok(r, 201)
    assert r.headers["ETag"] == f'W/"{lic["version"] + 1}"'
    links = made["links"]
    assert sorted((lk["source"], lk["kind"], lk["line_no"]) for lk in links) == [
        ("declaration", "export", 1),
        ("declaration", "export", 2),
    ]
    assert sorted(lk["value"] for lk in links) == ["20000.2500", "25000.2500"]
    assert {lk["customs_declaration_id"] for lk in links} == {sb["id"]}
    assert {lk["document_ref"] for lk in links} == {sb["number"]}
    assert made["eo_fulfilled_value"] == "45000.5000"
    assert made["status"] == "obligation_fulfilled"

    # Again: the lines are already linked.
    again = await _from_declaration(client, ws, made, sb["id"])
    await refused(again, 409, "licence_link_duplicate")


async def test_ac5_line_numbers_pick_lines(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws, currency="USD")
    sb = await _filed_export(client, ws)
    made = ok(await _from_declaration(client, ws, lic, sb["id"], line_nos=[2]), 201)
    [only] = made["links"]
    assert (only["line_no"], only["value"]) == (2, "25000.2500")
    r = await _from_declaration(client, ws, made, sb["id"], line_nos=[9])
    await refused(r, 422, "declaration_line_unknown")
    # Nothing was linked by the refused call.
    assert len((await _get(client, ws, made))["links"]) == 1


async def test_ac5_another_currency_is_refused_never_converted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, currency="USD")
    eur = await _filed_export(client, ws, currency="EUR")
    r = await _from_declaration(client, ws, lic, eur["id"])
    await refused(r, 422, "link_currency_mismatch")
    assert (await _get(client, ws, lic))["links"] == []


async def test_ac5_a_draft_declaration_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws, currency="USD")
    draft = await _filed_export(client, ws, number=None, declaration_date=None)
    assert draft["status"] == "draft"
    r = await _from_declaration(client, ws, lic, draft["id"])
    await refused(r, 422, "declaration_not_final")
    r = await _from_declaration(client, ws, lic, str(uuid.uuid4()))
    await refused(r, 422, "declaration_not_found")


async def test_ac5_a_declaration_link_can_be_removed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, currency="USD", eo_required_value="45000.50")
    sb = await _filed_export(client, ws)
    made = ok(await _from_declaration(client, ws, lic, sb["id"]), 201)
    assert made["status"] == "obligation_fulfilled"
    gone = ok(
        await client.delete(
            f"{LICENCES}/{lic['id']}/links/{made['links'][0]['id']}",
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert gone["status"] == "active"
    assert len(gone["links"]) == 1


# ---------------------------------------------------------------- AC6


async def test_ac6_next_due_is_the_nearest_open_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, import_valid_until="2027-09-30", eo_due_on="2028-03-31")
    assert lic["closing_due_on"] is None  # the pack states no closing deadline as a parameter
    assert lic["next_due"] == {"kind": "import_validity", "on": "2027-09-30"}

    sooner = await create(client, ws, import_valid_until="2027-09-30", eo_due_on="2027-06-30")
    assert sooner["next_due"] == {"kind": "obligation_due", "on": "2027-06-30"}
    listed = ok(await client.get(LICENCES, headers=ws.headers()))
    assert {i["id"]: i["next_due"]["kind"] for i in listed["items"]} == {
        lic["id"]: "import_validity",
        sooner["id"]: "obligation_due",
    }

    # Obligation met: only the import validity is left; closing: nothing.
    done = ok(await link(client, ws, sooner, **export_line("350000.00")), 201)
    assert done["next_due"] == {"kind": "import_validity", "on": "2027-09-30"}
    applied = ok(await _transition(client, ws, done, "closure_applied"))
    assert applied["next_due"] is None


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lic = await create(client, ws, currency="USD")
    sb = await _filed_export(client, ws)
    other = other_ws.headers()
    r = await _transition(client, other_ws, lic, "closure_applied", headers=other)
    assert r.status_code == 404
    r = await _from_declaration(client, other_ws, lic, sb["id"], headers=other)
    assert r.status_code == 404
    assert (await _get(client, ws, lic))["status"] == "active"
    # Timers and tasks are the workspace's own.
    assert await _timers(other_ws, lic["id"]) == []


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws, currency="USD")
    sb = await _filed_export(client, ws)
    for role in (Role.VIEWER, Role.OPERATIONS, Role.SALES, Role.ADMIN):
        headers = await ws.add_member(role)
        r = await _transition(client, ws, lic, "closure_applied", headers=headers)
        assert r.status_code == 403, role
        r = await _from_declaration(client, ws, lic, sb["id"], headers=headers)
        assert r.status_code == 403, role
    finance = await ws.add_member(Role.FINANCE)
    linked = ok(await _from_declaration(client, ws, lic, sb["id"], headers=finance), 201)
    assert ok(await _transition(client, ws, linked, "closure_applied", headers=finance))
    # Reading the next due date needs no finance access.
    ops = await ws.add_member(Role.OPERATIONS)
    shown = ok(await client.get(f"{LICENCES}/{lic['id']}", headers=ops))
    assert shown["amounts_visible"] is False
    assert "next_due" in shown


async def test_ac7_request_shapes(client: httpx.AsyncClient, ws: Workspace) -> None:
    lic = await create(client, ws, currency="USD")
    url = f"{LICENCES}/{lic['id']}/links/from-declaration"
    good = {"customs_declaration_id": str(uuid.uuid4())}
    assert (await client.post(url, json=good, headers=ws.headers())).status_code == 428
    for bad in (
        {},
        {**good, "line_nos": []},
        {**good, "line_nos": [0]},
        {**good, "surprise": True},
        {"customs_declaration_id": "nope"},
    ):
        r = await client.post(url, json=bad, headers=if_match(ws.headers(), lic["version"]))
        assert r.status_code == 422, bad
    stale = if_match(ws.headers(), lic["version"] + 3)
    assert (await client.post(url, json=good, headers=stale)).status_code == 412


# ---------------------------------------------------------------- review fixes


async def test_closing_audit_keeps_the_application_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws)
    applied = ok(await _transition(client, ws, lic, "closure_applied"))
    ok(await _transition(client, ws, applied, "closed", "EODC-2028-77", "2028-03-15"))
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_id == uuid.UUID(lic["id"]))
        rows = list((await s.execute(stmt)).scalars().all())
    [closing] = [r for r in rows if r.changes.get("status", {}).get("to") == "closed"]
    assert closing.changes["closing_ref"] == {"from": "EODC-APP-2028-0012", "to": "EODC-2028-77"}
    assert closing.changes["closed_on"] == {"from": "2028-02-10", "to": "2028-03-15"}


async def test_a_licence_recorded_after_its_dates_expires_at_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        import_valid_until="2026-11-20",
        eo_due_on="2026-11-25",
        eo_required_value="900.00",
    )
    assert lic["status"] == "expired"
    assert len(await _events(ws, lic["id"], "licence.expired")) == 1
    assert [t for t in await _tasks(ws, lic["id"]) if "expired" in t.title]
    assert await _pending(ws, lic["id"]) == {}


async def test_removing_a_link_after_the_due_date_expires_the_licence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        import_valid_until="2026-12-15",
        eo_due_on="2026-12-20",
        eo_required_value="900.00",
    )
    lic = ok(await link(client, ws, lic, **export_line("900.00")), 201)
    assert lic["status"] == "obligation_fulfilled"
    with clock.frozen_at(datetime(2026, 12, 25, 10, 0, tzinfo=UTC)):
        r = await client.delete(
            f"{LICENCES}/{lic['id']}/links/{lic['links'][0]['id']}",
            headers=if_match(ws.headers(), lic["version"]),
        )
        assert ok(r)["status"] == "expired"
    assert len(await _events(ws, lic["id"], "licence.expired")) == 1


async def test_raising_the_required_value_after_the_due_date_expires_the_licence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(
        client,
        ws,
        import_valid_until="2026-12-15",
        eo_due_on="2026-12-20",
        eo_required_value="900.00",
    )
    lic = ok(await link(client, ws, lic, **export_line("900.00")), 201)
    with clock.frozen_at(datetime(2026, 12, 25, 10, 0, tzinfo=UTC)):
        r = await client.patch(
            f"{LICENCES}/{lic['id']}",
            json={"eo_required_value": "5000.00"},
            headers=if_match(ws.headers(), lic["version"]),
        )
        assert ok(r)["status"] == "expired"


async def test_another_workspaces_declaration_is_not_found(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    other = await make_workspace()
    theirs = await _filed_export(client, other)
    lic = await create(client, ws, currency="USD")
    r = await _from_declaration(client, ws, lic, theirs["id"])
    await refused(r, 422, "declaration_not_found")


async def _import_declaration(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """A filed bill of entry (ORM, synthetic) with two lines worth 1000 USD each."""
    supplier = await make_party(client, ws, name="Synthetic Supplier GmbH")
    ship = await make_shipment(
        client,
        ws,
        supplier,
        trade_direction="import",
        origin_country="DE",
        destination_country="IN",
        pol="DEHAM",
        pod="INNSA",
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        decl = CustomsDeclaration(
            tenant_id=ws.tenant_id,
            shipment_id=uuid.UUID(ship["id"]),
            country="IN",
            type_code="BILL_OF_ENTRY",
            trade_direction=TradeDirection.IMPORT,
            status=CustomsDeclarationStatus.FILED,
            status_since=NOW,
            number="BE-7654321",
            declaration_date=NOW.date(),
            currency="USD",
            value=Decimal("2000.00"),
            base_currency="INR",
            value_basis="CIF",
        )
        s.add(decl)
        await s.flush()
        s.add_all(
            CustomsDeclarationLine(
                tenant_id=ws.tenant_id,
                declaration_id=decl.id,
                line_no=n,
                description=f"Synthetic resin grade {n}",
                value=Decimal("1000.00"),
            )
            for n in (1, 2)
        )
        await s.flush()
        return {"id": str(decl.id), "number": "BE-7654321"}


async def test_import_declaration_lines_debit_the_chosen_item(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lic = await create(client, ws, currency="USD")
    boe = await _import_declaration(client, ws)
    # An import declaration names the item it uses.
    r = await _from_declaration(client, ws, lic, boe["id"])
    await refused(r, 422, "declaration_direction_import")
    item = lic["items"][0]
    made = ok(await _from_declaration(client, ws, lic, boe["id"], item_id=item["id"]), 201)
    assert sorted((lk["kind"], lk["source"], lk["line_no"]) for lk in made["links"]) == [
        ("import", "declaration", 1),
        ("import", "declaration", 2),
    ]
    assert made["items"][0]["used_value"] == "2000.0000"
    assert made["eo_fulfilled_value"] == "0.0000"
