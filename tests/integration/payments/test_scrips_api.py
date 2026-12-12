"""Duty-credit scrips over HTTP (ADR 0377, INC-03): recording a RoDTEP e-scrip with the pack's
validity and idempotency, the codes for programmes without scrips and mismatched claims, using and
transferring credit to a closed scrip, reversing an entry, the expiry reminders and the expiry
itself through the timer machinery, the pack's scrip terms, list filters and paging, tenant
isolation (RLS on all three tables) and finance permissions. Synthetic data."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.notification import Notification
from app.models.outbox import Timer
from app.models.payments import IncentiveClaim
from app.models.scrip import Scrip, ScripIncentiveLink, ScripMovement
from app.models.task import Task
from app.packs.registry import get_pack
from app.repositories.unit_of_work import UnitOfWork
from app.services import scrip_service
from app.services.scrip_timers import handle_scrip_expiry
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import declaration
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, customer, if_match, ok, shipment

SCRIPS = f"{API}/scrips"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def claim(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    programme: str = "RODTEP",
    status: str = "received",
    amount: str | None = "125000",
    currency: str = "INR",
    ref: str = "1234567",
) -> str:
    """A claim on a synthetic shipment, its credit recorded (`received`) unless told otherwise."""
    cust = await customer(client, ws)
    ship = await shipment(client, ws, cust, None)
    claim_id = uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(
            IncentiveClaim(
                id=claim_id,
                tenant_id=ws.tenant_id,
                pack_code="IN",
                programme_code=programme,
                shipment_id=uuid.UUID(ship["id"]),
                declaration_ref=ref,
                declaration_date=date(2026, 11, 2),
                declaration_data={},
                currency=currency,
                expected_amount=Decimal(amount) if amount else None,
                received_amount=Decimal(amount) if amount and status == "received" else None,
                status=status,
                blockers=[],
                version=1,
            )
        )
    return str(claim_id)


def body(**kw: Any) -> dict[str, Any]:
    return {
        "number": f"RODTEP-2026-SYN-{uuid.uuid4().hex[:5].upper()}",
        "programme_code": "RODTEP",
        "currency": "INR",
        "face_value": "125000",
        "issued_on": "2026-11-20",
        **kw,
    }


async def record(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    return ok(await client.post(SCRIPS, json=body(**kw), headers=headers or ws.headers()), code)


async def utilise(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str,
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{SCRIPS}/{s['id']}/utilise",
        json={"amount": amount, "reference": "BOE-7654321", **kw},
        headers=if_match(headers or ws.headers(), version or s["version"]),
    )


async def transfer(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    amount: str,
    price: str,
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{SCRIPS}/{s['id']}/transfer",
        json={"amount": amount, "counterparty": "Synthetic Imports LLP", "price": price, **kw},
        headers=if_match(headers or ws.headers(), version or s["version"]),
    )


async def reverse(
    client: httpx.AsyncClient,
    ws: Workspace,
    s: dict[str, Any],
    movement_id: str,
    reason: str | None = "Entered against the wrong scrip",
    *,
    version: int | None = None,
) -> httpx.Response:
    params = {"reason": reason} if reason is not None else None
    return await client.delete(
        f"{SCRIPS}/{s['id']}/movements/{movement_id}",
        params=params,
        headers=if_match(ws.headers(), version or s["version"]),
    )


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def _timers(ws: Workspace, scrip_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.subject_id == uuid.UUID(scrip_id)).order_by(Timer.due_at)
        return list((await s.execute(stmt)).scalars().all())


async def _tasks(ws: Workspace, scrip_id: str) -> list[Task]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Task).where(Task.record_id == uuid.UUID(scrip_id)).order_by(Task.created_at)
        return list((await s.execute(stmt)).scalars().all())


async def _events(ws: Workspace, scrip_id: str, type_: str | None = None) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(scrip_id))
        if type_ is not None:
            stmt = stmt.where(DomainEvent.type == type_)
        return list((await s.execute(stmt.order_by(DomainEvent.created_at))).scalars().all())


async def _fire(ws: Workspace, at: datetime) -> int:
    with clock.frozen_at(at):
        return (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)).fired


# ---------------------------------------------------------------- AC1


async def test_ac1_rodtep_scrip_takes_the_packs_validity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    claim_id = await claim(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"scrip-{uuid.uuid4().hex[:8]}"}
    payload = body(number="RODTEP-2026-SYN-00042", incentive_ids=[claim_id])
    r = await client.post(SCRIPS, json=payload, headers=headers)
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["expires_on"] == "2028-11-20"
    assert made["balance_amount"] == "125000.0000"
    assert (made["status"], made["status_label"]) == ("active", "Active")
    assert made["programme_name"] == "RoDTEP"
    assert (made["pack_code"], made["programme_code"]) == ("IN", "RODTEP")
    assert made["face_value"] == "125000.0000"
    assert (made["utilised_amount"], made["transferred_amount"]) == ("0.0000", "0.0000")
    assert made["credited_total"] == "125000.0000"
    assert made["incentive_ids"] == [claim_id]
    assert made["transfer_discount"] == "0.0000"
    assert made["movements"] == []
    assert made["amounts_visible"] is True
    assert made["version"] == 1

    # The same Idempotency-Key replays the first answer; nothing is recorded twice.
    again = ok(await client.post(SCRIPS, json=payload, headers=headers), 201)
    assert again["id"] == made["id"]
    listed = ok(await client.get(SCRIPS, headers=ws.headers()))
    assert [s["id"] for s in listed["items"]] == [made["id"]]
    got = await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers())
    assert ok(got)["number"] == "RODTEP-2026-SYN-00042"
    assert got.headers["ETag"] == 'W/"1"'

    # Two reminders and the expiry, keyed per scrip and offset.
    timers = await _timers(ws, made["id"])
    assert [(t.kind, t.dedupe_key, t.due_at, t.payload) for t in timers] == [
        (
            "scrip.expiry",
            f"scrip:{made['id']}:expiry:60",
            datetime(2028, 9, 21, tzinfo=UTC),
            {"expires_on": "2028-11-20", "days_before": 60},
        ),
        (
            "scrip.expiry",
            f"scrip:{made['id']}:expiry:15",
            datetime(2028, 11, 5, tzinfo=UTC),
            {"expires_on": "2028-11-20", "days_before": 15},
        ),
        (
            "scrip.expiry",
            f"scrip:{made['id']}:expiry:0",
            datetime(2028, 11, 20, tzinfo=UTC),
            {"expires_on": "2028-11-20", "days_before": 0},
        ),
    ]


async def test_ac1_rosctl_and_an_explicit_expiry_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rosctl = await record(client, ws, programme_code="rosctl", face_value="5000.50")
    assert (rosctl["programme_code"], rosctl["programme_name"]) == ("ROSCTL", "RoSCTL")
    assert rosctl["expires_on"] == "2028-11-20"
    assert rosctl["credited_total"] is None
    given = await record(client, ws, expires_on="2027-06-30", notes="Authority's own date")
    assert given["expires_on"] == "2027-06-30"
    assert given["notes"] == "Authority's own date"


async def test_ac1_events_carry_no_amounts_and_audit_does(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws, face_value="123456.75")
    events = await _events(ws, made["id"])
    assert [e.type for e in events] == ["scrip.created"]
    assert "123456" not in str(events[0].payload)
    assert events[0].payload["number"] == made["number"]
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "scrip", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert any("123,456.75" in (h.get("summary") or "") for h in history["items"])


@pytest.mark.parametrize(
    ("overrides", "status", "error"),
    [
        ({"currency": "ABC"}, 422, "currency_invalid"),
        ({"face_value": "100.123"}, 422, "amount_precision"),
        ({"expires_on": "2026-11-20"}, 422, "scrip_dates"),
        ({"expires_on": "2026-11-01"}, 422, "scrip_dates"),
        ({"programme_code": "NOPE"}, 422, "programme_unknown"),
        ({"incentive_ids": [str(uuid.uuid4())]}, 422, "incentive_not_found"),
    ],
)
async def test_ac1_validation_codes(
    client: httpx.AsyncClient,
    ws: Workspace,
    overrides: dict[str, Any],
    status: int,
    error: str,
) -> None:
    r = await client.post(SCRIPS, json=body(**overrides), headers=ws.headers())
    assert r.status_code == status, r.text
    assert code(r) == error


async def test_ac1_request_shape_and_duplicate_numbers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for bad in (
        {"face_value": 125000.5},
        {"face_value": "0"},
        {"face_value": "-1"},
        {"number": ""},
        {"surprise": True},
    ):
        r = await client.post(SCRIPS, json=body(**bad), headers=ws.headers())
        assert r.status_code == 422, (bad, r.text)
    made = await record(client, ws, number="RODTEP-DUP-1")
    r = await client.post(SCRIPS, json=body(number="RODTEP-DUP-1"), headers=ws.headers())
    assert r.status_code == 409
    assert code(r) == "scrip_exists"
    # The same number under another programme is another scrip.
    other = await record(client, ws, number="RODTEP-DUP-1", programme_code="ROSCTL")
    assert other["id"] != made["id"]


# ---------------------------------------------------------------- AC2


async def test_ac2_programme_without_scrips(client: httpx.AsyncClient, ws: Workspace) -> None:
    for programme in ("DRAWBACK", "IGST_REFUND", "ADVANCE_AUTHORISATION"):
        r = await client.post(SCRIPS, json=body(programme_code=programme), headers=ws.headers())
        assert r.status_code == 422, r.text
        assert code(r) == "programme_has_no_scrips"


async def test_ac2_a_pack_without_programmes(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    r = await client.post(SCRIPS, json=body(currency="EUR"), headers=de.headers())
    assert r.status_code == 422
    assert code(r) == "programme_unknown"


async def test_ac2_linked_claims_must_match_and_be_credited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rosctl = await claim(client, ws, programme="ROSCTL")
    r = await client.post(SCRIPS, json=body(incentive_ids=[rosctl]), headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == "incentive_programme_mismatch"

    for status in ("claimed", "sanctioned", "eligible"):
        pending = await claim(client, ws, status=status)
        r = await client.post(SCRIPS, json=body(incentive_ids=[pending]), headers=ws.headers())
        assert r.status_code == 422, status
        assert code(r) == "incentive_not_credited"

    usd = await claim(client, ws, currency="USD")
    r = await client.post(SCRIPS, json=body(incentive_ids=[usd]), headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == "incentive_currency_mismatch"

    # Several credited claims: their sum is shown beside the face value, not required to match.
    a = await claim(client, ws, amount="60000")
    b = await claim(client, ws, amount="64000.50")
    made = await record(client, ws, incentive_ids=[a, b, a])
    assert sorted(made["incentive_ids"]) == sorted([a, b])
    assert made["credited_total"] == "124000.5000"
    assert made["face_value"] == "125000.0000"
    # A claim's credit can be split over two scrips.
    second = await record(client, ws, face_value="1000", incentive_ids=[a])
    assert second["credited_total"] == "60000.0000"


# ---------------------------------------------------------------- AC3


async def test_ac3_use_then_transfer_closes_the_scrip(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws)
    cust = await customer(client, ws)
    ship = await shipment(client, ws, cust, None)
    boe = await declaration(client, ws, ship["id"])
    r = await utilise(client, ws, made, "50000", on="2026-11-25", customs_declaration_id=boe["id"])
    used = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert (used["status"], used["status_label"]) == ("partly_used", "Partly used")
    assert (used["utilised_amount"], used["balance_amount"]) == ("50000.0000", "75000.0000")
    [m] = used["movements"]
    assert (m["kind"], m["amount"], m["on"], m["reference"]) == (
        "utilise",
        "50000.0000",
        "2026-11-25",
        "BOE-7654321",
    )
    assert m["customs_declaration_id"] == boe["id"]
    assert (m["price"], m["discount"], m["reversed_at"]) == (None, None, None)

    done = ok(await transfer(client, ws, used, "75000", "73500"))
    assert (done["status"], done["status_label"]) == ("transferred", "Transferred")
    assert done["balance_amount"] == "0.0000"
    assert done["transferred_amount"] == "75000.0000"
    assert done["utilised_amount"] == "50000.0000"
    assert done["transfer_discount"] == "1500.0000"
    sale = done["movements"][1]
    assert (sale["kind"], sale["counterparty"], sale["price"], sale["discount"]) == (
        "transfer",
        "Synthetic Imports LLP",
        "73500.0000",
        "1500.0000",
    )
    assert sale["on"] == "2026-12-01"  # today, in the workspace's zone

    # Closed: any further movement is 409, even with the old ETag (status before version).
    for r in (
        await utilise(client, ws, done, "1"),
        await transfer(client, ws, done, "1", "1"),
        await utilise(client, ws, done, "1", version=used["version"]),
    ):
        assert r.status_code == 409, r.text
        assert code(r) == "scrip_closed"
    types = [e.type for e in await _events(ws, made["id"])]
    assert types == ["scrip.created", "scrip.utilised", "scrip.transferred"]


async def test_ac3_using_the_whole_balance_is_used(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws, face_value="1000")
    sold = ok(await transfer(client, ws, made, "400", "390"))
    used = ok(await utilise(client, ws, sold, "600"))
    assert (used["status"], used["balance_amount"]) == ("used", "0.0000")
    assert used["transfer_discount"] == "10.0000"
    r = await transfer(client, ws, used, "1", "1")
    assert code(r) == "scrip_closed"


async def test_ac3_movement_checks(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await record(client, ws, face_value="1000")
    r = await utilise(client, ws, made, "1000.01")
    assert (r.status_code, code(r)) == (422, "exceeds_scrip_balance")
    r = await transfer(client, ws, made, "1000.5", "900")
    assert (r.status_code, code(r)) == (422, "exceeds_scrip_balance")
    r = await utilise(client, ws, made, "10.001")
    assert (r.status_code, code(r)) == (422, "amount_precision")
    r = await transfer(client, ws, made, "10", "9.999")
    assert (r.status_code, code(r)) == (422, "amount_precision")
    r = await utilise(client, ws, made, "10", on="2026-11-19")
    assert (r.status_code, code(r)) == (422, "scrip_movement_date")
    r = await utilise(client, ws, made, "10", on="2028-11-20")
    assert (r.status_code, code(r)) == (422, "scrip_movement_date")
    r = await utilise(client, ws, made, "10", customs_declaration_id=str(uuid.uuid4()))
    assert (r.status_code, code(r)) == (422, "customs_declaration_not_found")
    r = await utilise(client, ws, made, "0")
    assert r.status_code == 422
    r = await client.post(
        f"{SCRIPS}/{made['id']}/utilise",
        json={"amount": "10"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 422  # the bill of entry is required
    r = await client.post(
        f"{SCRIPS}/{made['id']}/transfer",
        json={"amount": "10", "price": "9"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 422  # the buyer is required
    r = await client.post(
        f"{SCRIPS}/{made['id']}/utilise",
        json={"amount": "10", "reference": "BOE-1"},
        headers=ws.headers(),
    )
    assert r.status_code == 428
    r = await utilise(client, ws, made, "10", version=7)
    assert r.status_code == 412
    r = await utilise(client, ws, {"id": str(uuid.uuid4()), "version": 1}, "10")
    assert r.status_code == 404
    # Nothing above changed the scrip.
    got = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert (got["version"], got["balance_amount"], got["movements"]) == (1, "1000.0000", [])


async def test_ac3_a_programme_whose_scrips_cant_be_transferred(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = await record(client, ws)
    india = get_pack("IN")
    programmes = tuple(
        dataclasses.replace(
            p, scrip=dataclasses.replace(p.scrip, transferable=False) if p.scrip else None
        )
        for p in india.incentive_programs
    )
    fixed = dataclasses.replace(india, incentive_programs=programmes)
    monkeypatch.setattr(scrip_service, "pack_for", lambda tenant: fixed)
    r = await transfer(client, ws, made, "100", "95")
    assert (r.status_code, code(r)) == (422, "scrip_not_transferable")
    assert ok(await utilise(client, ws, made, "100"))["status"] == "partly_used"


# ---------------------------------------------------------------- AC4


async def test_ac4_reversal_restores_balance_and_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws)
    used = ok(await utilise(client, ws, made, "50000"))
    done = ok(await transfer(client, ws, used, "75000", "73500"))
    sale_id = done["movements"][1]["id"]

    back = ok(await reverse(client, ws, done, sale_id))
    assert (back["status"], back["balance_amount"]) == ("partly_used", "75000.0000")
    assert (back["utilised_amount"], back["transferred_amount"]) == ("50000.0000", "0.0000")
    assert back["transfer_discount"] == "0.0000"
    assert back["version"] == done["version"] + 1
    reversed_sale = back["movements"][1]
    assert reversed_sale["reversal_reason"] == "Entered against the wrong scrip"
    assert reversed_sale["reversed_at"] is not None
    assert back == {**used, "version": back["version"], "movements": back["movements"]}

    first = ok(await reverse(client, ws, back, used["movements"][0]["id"]))
    assert (first["status"], first["balance_amount"]) == ("active", "125000.0000")
    assert first["utilised_amount"] == "0.0000"
    assert [m["reversed_at"] is not None for m in first["movements"]] == [True, True]

    r = await reverse(client, ws, first, sale_id)
    assert (r.status_code, code(r)) == (409, "movement_reversed")
    # Already reversed answers 409 before the stale ETag would.
    r = await reverse(client, ws, first, sale_id, version=1)
    assert (r.status_code, code(r)) == (409, "movement_reversed")

    # The scrip can be used again; the history keeps every entry.
    again = ok(await transfer(client, ws, first, "125000", "120000"))
    assert (again["status"], again["transfer_discount"]) == ("transferred", "5000.0000")
    assert len(again["movements"]) == 3
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "scrip", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert any("reversed: Entered against" in (h.get("summary") or "") for h in history["items"])
    reversals = await _events(ws, made["id"], "scrip.movement_reversed")
    assert len(reversals) == 2


async def test_ac4_reversal_checks(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await record(client, ws)
    used = ok(await utilise(client, ws, made, "10"))
    movement_id = used["movements"][0]["id"]
    r = await reverse(client, ws, used, movement_id, reason=None)
    assert r.status_code == 422
    r = await reverse(client, ws, used, movement_id, reason="   ")
    assert (r.status_code, code(r)) == (422, "reversal_reason")
    r = await reverse(client, ws, used, str(uuid.uuid4()))
    assert r.status_code == 404
    r = await reverse(client, ws, used, movement_id, version=1)
    assert r.status_code == 412
    other = await record(client, ws)
    r = await reverse(client, ws, other, movement_id)
    assert r.status_code == 404  # an entry of another scrip
    r = await client.delete(
        f"{SCRIPS}/{used['id']}/movements/{movement_id}",
        params={"reason": "x"},
        headers=ws.headers(),
    )
    assert r.status_code == 428


# ---------------------------------------------------------------- AC5


async def test_ac5_reminders_fire_once_each_and_the_scrip_expires(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPERATIONS)
    made = await record(client, ws)
    used = ok(await utilise(client, ws, made, "25000"))

    assert await _fire(ws, datetime(2028, 9, 20, 23, 0, tzinfo=UTC)) == 0
    at60 = datetime(2028, 9, 21, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at60) == 1
    assert await _fire(ws, at60) == 0
    [task] = await _tasks(ws, made["id"])
    assert (task.record_type, task.subject_type) == ("scrip", "scrip")
    assert task.assignee_user_id is None  # finance's task, not one person's
    assert task.title == f"Use or transfer scrip {made['number']} (RoDTEP) before 20 Nov 2028"
    assert task.dedupe_key == f"scrip:{made['id']}:expiry:60:2028-11-20"
    assert "INR 100,000.00 is left" in (task.detail or "")
    [expiring] = await _events(ws, made["id"], "scrip.expiring")
    assert (expiring.payload["days_left"], expiring.payload["task_id"]) == (60, str(task.id))

    # Finance members are told (owner and the finance member); operations is not.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        notes = list(
            (
                await s.execute(
                    select(Notification).where(Notification.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert len(notes) == 2
    assert {n.kind for n in notes} == {"expiry_reminder"}
    assert all("expires in 60 days" in n.title for n in notes)
    bell = ok(await client.get(f"{API}/notifications", headers=finance))
    assert any(n["subject_id"] == made["id"] for n in bell["items"])
    quiet = ok(await client.get(f"{API}/notifications", headers=ops))
    assert not any(n.get("subject_id") == made["id"] for n in quiet["items"])
    listed = ok(
        await client.get(
            f"{API}/tasks",
            params={"subject_type": "scrip", "subject_id": made["id"]},
            headers=finance,
        )
    )
    assert [t["id"] for t in listed["items"]] == [str(task.id)]

    # Redelivered (at-least-once): nothing more.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timer = (
            await s.execute(
                select(Timer).where(Timer.dedupe_key == f"scrip:{made['id']}:expiry:60")
            )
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
        with clock.frozen_at(at60):
            await handle_scrip_expiry(ctx(ws), UnitOfWork(s), job)
    assert len(await _tasks(ws, made["id"])) == 1
    assert len(await _events(ws, made["id"], "scrip.expiring")) == 1

    assert await _fire(ws, datetime(2028, 11, 5, 0, 5, tzinfo=UTC)) == 1
    tasks = await _tasks(ws, made["id"])
    assert [t.dedupe_key for t in tasks][1] == f"scrip:{made['id']}:expiry:15:2028-11-20"
    before = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert before["status"] == "partly_used"

    at_expiry = datetime(2028, 11, 20, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at_expiry) == 1
    expired = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert (expired["status"], expired["status_label"]) == ("expired", "Expired")
    assert expired["balance_amount"] == "100000.0000"
    assert expired["version"] == before["version"] + 1
    assert len(await _events(ws, made["id"], "scrip.expired")) == 1
    assert len(await _tasks(ws, made["id"])) == 2
    with clock.frozen_at(at_expiry):
        r = await utilise(client, ws, expired, "10")
        assert (r.status_code, code(r)) == (409, "scrip_closed")
        # Closed answers before a stale ETag would.
        r = await transfer(client, ws, expired, "10", "9", version=used["version"])
        assert (r.status_code, code(r)) == (409, "scrip_closed")
        # A use dated before the expiry, recorded late, still goes in; the rest stays lapsed.
        late = ok(await utilise(client, ws, expired, "10", on="2028-11-19"))
    assert (late["status"], late["balance_amount"]) == ("expired", "99990.0000")
    assert used["version"] < expired["version"]


async def test_ac5_nothing_fires_for_a_scrip_used_up(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws, face_value="500")
    done = ok(await transfer(client, ws, made, "500", "480"))
    for at in (
        datetime(2028, 9, 21, 1, tzinfo=UTC),
        datetime(2028, 11, 5, 1, tzinfo=UTC),
        datetime(2028, 11, 20, 1, tzinfo=UTC),
    ):
        await _fire(ws, at)
    assert await _tasks(ws, made["id"]) == []
    got = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert (got["status"], got["version"]) == ("transferred", done["version"])


async def test_ac5_extending_the_expiry_brings_the_scrip_back_with_its_reminders(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws, issued_on="2026-11-20", expires_on="2027-01-15")
    # 60 days before 15 Jan 2027 was already past when it was recorded: no such reminder.
    assert [t.dedupe_key for t in await _timers(ws, made["id"])] == [
        f"scrip:{made['id']}:expiry:15",
        f"scrip:{made['id']}:expiry:0",
    ]
    assert await _fire(ws, datetime(2027, 1, 15, 0, 5, tzinfo=UTC)) == 2
    expired = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert expired["status"] == "expired"
    assert len(await _tasks(ws, made["id"])) == 1

    r = await client.patch(
        f"{SCRIPS}/{made['id']}",
        json={"expires_on": "2027-06-30"},
        headers=if_match(ws.headers(), expired["version"]),
    )
    assert r.status_code == 422  # a new expiry date needs its reason
    with clock.frozen_at(datetime(2027, 1, 16, 10, tzinfo=UTC)):
        extended = ok(
            await client.patch(
                f"{SCRIPS}/{made['id']}",
                json={"expires_on": "2027-06-30", "expiry_reason": "Extended by customs order"},
                headers=if_match(ws.headers(), expired["version"]),
            )
        )
    assert (extended["status"], extended["expires_on"]) == ("active", "2027-06-30")
    timers = await _timers(ws, made["id"])
    assert [(t.dedupe_key, t.status, t.due_at) for t in timers] == [
        (f"scrip:{made['id']}:expiry:60", "pending", datetime(2027, 5, 1, tzinfo=UTC)),
        (f"scrip:{made['id']}:expiry:15", "pending", datetime(2027, 6, 15, tzinfo=UTC)),
        (f"scrip:{made['id']}:expiry:0", "pending", datetime(2027, 6, 30, tzinfo=UTC)),
    ]
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "scrip", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert any("Extended by customs order" in (h.get("summary") or "") for h in history["items"])
    assert await _fire(ws, datetime(2027, 6, 15, 0, 5, tzinfo=UTC)) == 2  # 60 and 15 days
    assert len(await _tasks(ws, made["id"])) == 3
    assert await _fire(ws, datetime(2027, 6, 30, 0, 5, tzinfo=UTC)) == 1
    final = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert final["status"] == "expired"


async def test_ac5_notes_edit_and_patch_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await record(client, ws)
    noted = ok(
        await client.patch(
            f"{SCRIPS}/{made['id']}",
            json={"notes": "Keep for the March imports"},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert (noted["notes"], noted["version"]) == ("Keep for the March imports", 2)
    same = ok(
        await client.patch(
            f"{SCRIPS}/{made['id']}",
            json={"notes": "Keep for the March imports"},
            headers=if_match(ws.headers(), 2),
        )
    )
    assert same["version"] == 2
    for bad in (
        {"face_value": "1"},
        {"expiry_reason": "no date"},
        {"expires_on": None, "expiry_reason": "x"},
    ):
        r = await client.patch(
            f"{SCRIPS}/{made['id']}", json=bad, headers=if_match(ws.headers(), 2)
        )
        assert r.status_code == 422, bad
    r = await client.patch(
        f"{SCRIPS}/{made['id']}",
        json={"expires_on": "2026-11-20", "expiry_reason": "typo"},
        headers=if_match(ws.headers(), 2),
    )
    assert (r.status_code, code(r)) == (422, "scrip_dates")
    r = await client.patch(
        f"{SCRIPS}/{made['id']}", json={"notes": "x"}, headers=if_match(ws.headers(), 1)
    )
    assert r.status_code == 412


# ---------------------------------------------------------------- AC6


async def test_ac6_country_pack_shows_scrip_terms(client: httpx.AsyncClient, ws: Workspace) -> None:
    pack = ok(await client.get(f"{API}/country-packs/IN", headers=ws.headers()))
    by_code = {p["code"]: p for p in pack["programmes"]}
    for code_ in ("RODTEP", "ROSCTL"):
        terms = by_code[code_]["scrip"]
        assert terms["validity_months"] == 24
        assert terms["validity_from"] == "creation"
        assert terms["transferable"] is True
        assert terms["verified"] is False
        assert "79/2022" in terms["verify"]
        assert terms["sources"]
        assert all(s.startswith("https://") for s in terms["sources"])
    assert by_code["DRAWBACK"]["scrip"] is None


# ---------------------------------------------------------------- lists


async def test_list_filters_and_paging(client: httpx.AsyncClient, ws: Workspace) -> None:
    late = await record(client, ws, expires_on="2028-11-20")
    soon = await record(client, ws, expires_on="2027-03-31")
    rosctl = await record(client, ws, programme_code="ROSCTL", expires_on="2027-09-30")
    used = await record(client, ws, face_value="10", expires_on="2028-01-31")
    ok(await utilise(client, ws, used, "10"))

    listed = ok(await client.get(SCRIPS, headers=ws.headers()))
    assert [s["id"] for s in listed["items"]] == [soon["id"], rosctl["id"], used["id"], late["id"]]
    page = ok(await client.get(SCRIPS, params={"limit": 2}, headers=ws.headers()))
    assert [s["id"] for s in page["items"]] == [soon["id"], rosctl["id"]]
    rest = ok(
        await client.get(
            SCRIPS, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert [s["id"] for s in rest["items"]] == [used["id"], late["id"]]
    assert rest["next_cursor"] is None

    by_status = ok(
        await client.get(SCRIPS, params={"status": ["used", "transferred"]}, headers=ws.headers())
    )
    assert [s["id"] for s in by_status["items"]] == [used["id"]]
    by_programme = ok(
        await client.get(SCRIPS, params={"programme_code": "rosctl"}, headers=ws.headers())
    )
    assert [s["id"] for s in by_programme["items"]] == [rosctl["id"]]
    expiring = ok(
        await client.get(SCRIPS, params={"expiring_before": "2027-10-01"}, headers=ws.headers())
    )
    assert [s["id"] for s in expiring["items"]] == [soon["id"], rosctl["id"]]
    r = await client.get(SCRIPS, params={"status": "lost"}, headers=ws.headers())
    assert r.status_code == 422


async def test_a_scrip_is_a_record_with_comments_and_search(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await record(client, ws, number="RODTEP-SEARCH-4711")
    comment = ok(
        await client.post(
            f"{API}/comments",
            json={"subject_type": "scrip", "subject_id": made["id"], "body": "Sold via broker"},
            headers=ws.headers(),
        ),
        201,
    )
    assert comment["subject_type"] == "scrip"
    found = ok(
        await client.get(
            f"{API}/search",
            params={"q": "RODTEP-SEARCH-4711", "types": "scrip"},
            headers=ws.headers(),
        )
    )
    assert [h["subject_id"] for h in found["items"]] == [made["id"]]
    ops = await ws.add_member(Role.OPERATIONS)
    hidden = ok(await client.get(f"{API}/search", params={"q": "RODTEP-SEARCH"}, headers=ops))
    assert hidden["items"] == []


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    make_workspace: WorkspaceFactory,
) -> None:
    made = await record(client, ws)
    used = ok(await utilise(client, ws, made, "100"))
    movement_id = used["movements"][0]["id"]
    other = other_ws.headers()
    assert (await client.get(f"{SCRIPS}/{made['id']}", headers=other)).status_code == 404
    r = await client.patch(
        f"{SCRIPS}/{made['id']}", json={"notes": "x"}, headers=if_match(other, used["version"])
    )
    assert r.status_code == 404
    assert (await utilise(client, other_ws, used, "1")).status_code == 404
    assert (await transfer(client, other_ws, used, "1", "1")).status_code == 404
    assert (await reverse(client, other_ws, used, movement_id)).status_code == 404
    assert ok(await client.get(SCRIPS, headers=other))["items"] == []
    # Another workspace's claim can't be linked.
    theirs = await claim(client, other_ws)
    r = await client.post(SCRIPS, json=body(incentive_ids=[theirs]), headers=ws.headers())
    assert code(r) == "incentive_not_found"
    # Scrip numbers are unique per workspace only.
    india = await make_workspace(country="IN", currency="INR")
    mine = await record(client, india, number=made["number"])
    assert mine["id"] != made["id"]


async def test_ac7_rls_on_all_three_tables(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    claim_id = await claim(client, ws)
    made = await record(client, ws, incentive_ids=[claim_id])
    ok(await utilise(client, ws, made, "100"))
    sid = uuid.UUID(made["id"])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(Scrip))).scalar_one() == 1
        links = select(func.count()).select_from(ScripIncentiveLink)
        assert (await s.execute(links)).scalar_one() == 1
        moves = select(func.count()).select_from(ScripMovement)
        assert (await s.execute(moves)).scalar_one() == 1
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        for model in (Scrip, ScripIncentiveLink, ScripMovement):
            count = (await s.execute(select(func.count()).select_from(model))).scalar_one()
            assert count == 0, model
        assert (await s.execute(select(Scrip).where(Scrip.id == sid))).first() is None


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await record(client, ws)
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER, Role.PURCHASING):
        headers = await ws.add_member(role)
        assert (await client.get(SCRIPS, headers=headers)).status_code == 403, role
        assert (await client.get(f"{SCRIPS}/{made['id']}", headers=headers)).status_code == 403
        r = await client.post(SCRIPS, json=body(), headers=headers)
        assert r.status_code == 403, role
        assert (await utilise(client, ws, made, "1", headers=headers)).status_code == 403
        assert (await transfer(client, ws, made, "1", "1", headers=headers)).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    mine = await record(client, ws, headers=finance)
    assert mine["amounts_visible"] is True
    used = ok(await utilise(client, ws, mine, "1000", headers=finance))
    assert used["balance_amount"] == "124000.0000"
    admin = await ws.add_member(Role.ADMIN)
    assert ok(await client.get(f"{SCRIPS}/{made['id']}", headers=admin))["id"] == made["id"]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        created = (
            await s.execute(
                select(func.count()).where(
                    AuditLog.subject_id == uuid.UUID(mine["id"]), AuditLog.action == "create"
                )
            )
        ).scalar_one()
    assert created == 1


async def test_ac7_every_write_needs_finance_write(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """finance:read is not enough to write. Admins hold finance:read without finance:write
    (ROLE_PERMISSIONS): they read scrips and their amounts but get 403 on each write, as does
    every role without finance access. Nothing changes."""
    made = await record(client, ws)
    used = ok(await utilise(client, ws, made, "100"))
    movement_id = used["movements"][0]["id"]
    scrip_url = f"{SCRIPS}/{made['id']}"
    for role in (Role.ADMIN, Role.OPERATIONS, Role.SALES, Role.VIEWER, Role.PURCHASING):
        headers = await ws.add_member(role)
        writes = {
            "create": await client.post(SCRIPS, json=body(), headers=headers),
            "update": await client.patch(
                scrip_url, json={"notes": "x"}, headers=if_match(headers, used["version"])
            ),
            "utilise": await utilise(client, ws, used, "1", headers=headers),
            "transfer": await transfer(client, ws, used, "1", "1", headers=headers),
            "reverse": await client.delete(
                f"{scrip_url}/movements/{movement_id}",
                params={"reason": "Entered against the wrong scrip"},
                headers=if_match(headers, used["version"]),
            ),
        }
        for action, r in writes.items():
            assert r.status_code == 403, (role, action, r.text)
        if role is Role.ADMIN:
            seen = ok(await client.get(scrip_url, headers=headers))
            assert (seen["amounts_visible"], seen["balance_amount"]) == (True, "124900.0000")
            assert [s["id"] for s in ok(await client.get(SCRIPS, headers=headers))["items"]] == [
                made["id"]
            ]
    after = ok(await client.get(scrip_url, headers=ws.headers()))
    assert (after["version"], after["balance_amount"], after["notes"]) == (
        used["version"],
        "124900.0000",
        used["notes"],
    )
    assert [m["reversed_at"] for m in after["movements"]] == [None]


# ---------------------------------------------------------------- AC5 in the workspace's zone


async def _set_zone(client: httpx.AsyncClient, ws: Workspace, zone: str) -> None:
    r = await client.patch(f"{API}/workspace", json={"timezone": zone}, headers=ws.headers())
    assert r.status_code == 200, r.text


async def test_ac5_west_of_utc_the_scrip_expires_at_local_midnight(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Timers fire at 00:00 in the workspace's zone: in Los Angeles the day-0 timer is due at
    08:00 UTC on the expiry date, so the scrip never expires while the local date is still the
    day before (and a movement that day can't bring it back from `expired`)."""
    await _set_zone(client, ws, "America/Los_Angeles")
    made = await record(client, ws, issued_on="2026-11-20", expires_on="2027-01-15")
    assert [(t.dedupe_key, t.due_at) for t in await _timers(ws, made["id"])] == [
        (f"scrip:{made['id']}:expiry:15", datetime(2026, 12, 31, 8, tzinfo=UTC)),
        (f"scrip:{made['id']}:expiry:0", datetime(2027, 1, 15, 8, tzinfo=UTC)),
    ]
    # 00:05 UTC on 15 Jan is 16:05 on 14 Jan in Los Angeles: only the 15-day reminder is due.
    eve = datetime(2027, 1, 15, 0, 5, tzinfo=UTC)
    assert await _fire(ws, eve) == 1
    (task,) = await _tasks(ws, made["id"])
    assert task.due_at == datetime(2027, 1, 15, 8, tzinfo=UTC)
    with clock.frozen_at(eve):
        used = ok(await utilise(client, ws, made, "100"))
    assert (used["status"], used["movements"][0]["on"]) == ("partly_used", "2027-01-14")

    at_expiry = datetime(2027, 1, 15, 8, 5, tzinfo=UTC)
    assert await _fire(ws, at_expiry) == 1
    expired = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert (expired["status"], expired["balance_amount"]) == ("expired", "124900.0000")
    with clock.frozen_at(at_expiry):
        r = await utilise(client, ws, expired, "10")
        assert (r.status_code, code(r)) == (409, "scrip_closed")
        late = ok(await utilise(client, ws, expired, "10", on="2027-01-14"))
    assert late["status"] == "expired"


async def test_ac5_an_expired_scrip_stays_expired_when_a_movement_follows(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The workspace moved west after the timers were set: the day-0 timer (00:00 UTC) fires
    while the local date is still the day before. A movement entered that local day goes in,
    but the scrip stays `expired` (the timer has run; it won't run again); reversing it too."""
    made = await record(client, ws, issued_on="2026-11-20", expires_on="2027-01-15")
    await _set_zone(client, ws, "America/Los_Angeles")
    at = datetime(2027, 1, 15, 0, 5, tzinfo=UTC)  # 14 Jan, 16:05 in Los Angeles
    assert await _fire(ws, at) == 2
    expired = ok(await client.get(f"{SCRIPS}/{made['id']}", headers=ws.headers()))
    assert expired["status"] == "expired"
    with clock.frozen_at(at):
        used = ok(await utilise(client, ws, expired, "100"))
        assert (used["status"], used["balance_amount"]) == ("expired", "124900.0000")
        assert used["movements"][0]["on"] == "2027-01-14"
        back = ok(await reverse(client, ws, used, used["movements"][0]["id"]))
    assert (back["status"], back["balance_amount"]) == ("expired", "125000.0000")
    # Only a new expiry date brings it back.
    with clock.frozen_at(at):
        extended = ok(
            await client.patch(
                f"{SCRIPS}/{made['id']}",
                json={"expires_on": "2027-06-30", "expiry_reason": "Extended by customs order"},
                headers=if_match(ws.headers(), back["version"]),
            )
        )
    assert extended["status"] == "active"


async def test_ac5_on_the_expiry_date_a_movement_is_closed_before_the_timer_runs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """From local midnight on the expiry date the rest has lapsed, even if the expiry timer
    hasn't run yet (a late worker): a movement for that day is 409 `scrip_closed`, not a date
    error; one dated before still goes in late. (Before the date has come, a movement dated on it
    is a date error: `test_ac3_movement_checks`.)"""
    await _set_zone(client, ws, "Asia/Kolkata")
    made = await record(client, ws, issued_on="2026-11-20", expires_on="2027-01-15")
    with clock.frozen_at(datetime(2027, 1, 14, 20, tzinfo=UTC)):  # 15 Jan, 01:30 in Kolkata
        r = await utilise(client, ws, made, "10")
        assert (r.status_code, code(r)) == (409, "scrip_closed")
        late = ok(await utilise(client, ws, made, "10", on="2027-01-14"))
    assert late["status"] == "expired"
