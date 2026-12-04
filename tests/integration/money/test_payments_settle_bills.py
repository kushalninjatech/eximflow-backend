"""Outgoing payments settle supplier bills (#396, ADR 0372) over HTTP and against the real
database: settle on record, reverse on cancel, link validation, the bill's cancel/archive guard,
the row lock under two concurrent recordings, unlinked payments unchanged, permissions and tenant
isolation. One test per acceptance criterion (`test_acN_*`), plus the ticket's edge cases.
Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.api.deps import get_numbering_service
from app.core import clock
from app.core.constants import Role
from app.core.exceptions import ConflictError
from app.core.money_constants import OutgoingPaymentTransition
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.buying import VendorBill
from app.repositories.money import OutgoingPaymentRepository
from app.repositories.orders import PurchaseOrderRepository
from app.repositories.payments import PaymentLookups
from app.schemas.money import OutgoingPaymentTransitionRequest
from app.services.outgoing_payment_service import OutgoingPaymentService
from tests.integration.buying.support import (
    BILLS,
    TODAY,
    import_po,
    masters,
    receipt_line,
    receive,
)
from tests.integration.conftest import Workspace
from tests.integration.money.support import OUTGOING, outgoing, supplier
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import NOW, if_match, ok


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def problem(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    assert (body.get("details") or {}).get("code") == code, body
    return body


async def service_bill(
    client: httpx.AsyncClient,
    ws: Workspace,
    supplier_id: str,
    amount: str = "1000.00",
    *,
    currency: str = "USD",
    approve: bool = True,
) -> dict[str, Any]:
    """A supplier's service bill (ADR 0370) for `amount`, approved unless asked otherwise."""
    body = {
        "kind": "service",
        "supplier_id": supplier_id,
        "supplier_bill_number": f"SB-{uuid.uuid4().hex[:6].upper()}",
        "bill_date": "2026-11-28",
        "currency": currency,
        "lines": [
            {
                "cost_category": "freight",
                "description": "Ocean freight NSA-HAM 1x40HC",
                "amount": amount,
                "tax_amount": "0",
            }
        ],
    }
    made = ok(await client.post(BILLS, json=body, headers=ws.headers()), 201)
    if not approve:
        return dict(made)
    return await move_bill(client, ws, made, "approved")


async def move_bill(
    client: httpx.AsyncClient,
    ws: Workspace,
    bill: dict[str, Any],
    to: str,
    reason: str | None = None,
    *,
    code: int = 200,
) -> dict[str, Any]:
    body: dict[str, Any] = {"to": to}
    if reason is not None:
        body["reason"] = reason
    r = await client.post(f"{BILLS}/{bill['id']}/transitions", json=body, headers=ws.headers())
    return dict(ok(r, code))


async def get_bill(client: httpx.AsyncClient, ws: Workspace, bill: dict[str, Any]) -> Any:
    return ok(await client.get(f"{BILLS}/{bill['id']}", headers=ws.headers()))


def balance(bill: dict[str, Any]) -> tuple[str, str, str]:
    return (bill["status"], bill["settled_amount"], bill["outstanding_amount"])


async def transition(
    client: httpx.AsyncClient,
    ws: Workspace,
    payment: dict[str, Any],
    to: str,
    reason: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if reason is not None:
        body["reason"] = reason
    return await client.post(
        f"{OUTGOING}/{payment['id']}/transitions",
        json=body,
        headers=if_match(ws.headers(), payment["version"]),
    )


async def record(client: httpx.AsyncClient, ws: Workspace, payment: dict[str, Any]) -> Any:
    return ok(await transition(client, ws, payment, "recorded"))


async def cancel(client: httpx.AsyncClient, ws: Workspace, payment: dict[str, Any]) -> Any:
    return ok(await transition(client, ws, payment, "cancelled", "Bank returned the transfer"))


async def get_payment(client: httpx.AsyncClient, ws: Workspace, payment: dict[str, Any]) -> Any:
    return ok(await client.get(f"{OUTGOING}/{payment['id']}", headers=ws.headers()))


async def bill_events(ws: Workspace, bill: dict[str, Any]) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(DomainEvent)
            .where(DomainEvent.subject_id == uuid.UUID(bill["id"]))
            .where(DomainEvent.type.like("vendor_bill.settle%"))
            .order_by(DomainEvent.created_at, DomainEvent.id)
        )
        return list(rows.scalars())


async def bill_audit(ws: Workspace, bill: dict[str, Any]) -> list[AuditLog]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(AuditLog)
            .where(AuditLog.subject_id == uuid.UUID(bill["id"]))
            .where(AuditLog.changes.has_key("settled_amount"))
            .order_by(AuditLog.created_at, AuditLog.id)
        )
        return list(rows.scalars())


# ---------------------------------------------------------------- AC1


async def test_ac1_two_payments_settle_a_bill_partly_then_fully(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    draft = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"])
    assert (draft["vendor_bill_id"], draft["vendor_bill_number"]) == (
        bill["id"],
        bill["supplier_bill_number"],
    )
    # A draft settles nothing.
    assert balance(await get_bill(client, ws, bill)) == ("approved", "0.0000", "1000.0000")

    recorded = await record(client, ws, draft)
    assert (recorded["status"], recorded["vendor_bill_id"]) == ("recorded", bill["id"])
    after_first = await get_bill(client, ws, bill)
    assert balance(after_first) == ("partially_paid", "400.0000", "600.0000")
    assert after_first["version"] == bill["version"] + 1

    # The second, recorded at once on create (`record: true`).
    second = await outgoing(client, ws, sup, "600.00", vendor_bill_id=bill["id"], record=True)
    assert second["status"] == "recorded"
    assert balance(await get_bill(client, ws, bill)) == ("paid", "1000.0000", "0.0000")

    events = await bill_events(ws, bill)
    assert [e.type for e in events] == ["vendor_bill.settled", "vendor_bill.settled"]
    assert [e.payload["payment_id"] for e in events] == [draft["id"], second["id"]]
    assert [e.payload["status"] for e in events] == ["partially_paid", "paid"]
    # No amounts in events (ADR 0025 §5): they sit in the audit entry.
    assert all(not {"amount", "outstanding"} & set(e.payload) for e in events)
    audit = await bill_audit(ws, bill)
    assert [a.changes["settled_amount"]["to"] for a in audit] == ["400.0000", "1000.0000"]
    assert [a.changes["outstanding_amount"]["to"] for a in audit] == ["600.0000", "0.0000"]
    assert audit[1].changes["status"] == {"from": "partially_paid", "to": "paid"}

    listed = ok(await client.get(OUTGOING, params={"payee_party_id": sup}, headers=ws.headers()))
    assert {p["vendor_bill_number"] for p in listed["items"]} == {bill["supplier_bill_number"]}


async def test_ac1_the_ticket_example_on_a_goods_bill(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "400")])
    body = {
        "purchase_order_id": po["id"],
        "supplier_bill_number": f"INV-{uuid.uuid4().hex[:6]}",
        "bill_date": TODAY.isoformat(),
        "lines": [
            {"purchase_order_line_id": po["lines"][0]["id"], "quantity": "400", "unit_price": "2.5"}
        ],
    }
    made = ok(await client.post(BILLS, json=body, headers=ws.headers()), 201)
    bill = await move_bill(client, ws, made, "approved", "Checked against the receipt")
    assert (bill["kind"], bill["total_amount"]) == ("goods", "1000.0000")

    p = await outgoing(client, ws, m.supplier, "400.00", vendor_bill_id=bill["id"])
    assert p["vendor_bill_number"] == body["supplier_bill_number"]
    await record(client, ws, p)
    got = await get_bill(client, ws, bill)
    assert balance(got) == ("partially_paid", "400.0000", "600.0000")


async def test_jpy_bill_paid_in_full(client: httpx.AsyncClient, ws: Workspace) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000", currency="JPY")
    await outgoing(client, ws, sup, "1000", currency="JPY", vendor_bill_id=bill["id"], record=True)
    assert balance(await get_bill(client, ws, bill)) == ("paid", "1000.0000", "0.0000")


# ---------------------------------------------------------------- AC2


async def test_ac2_more_than_the_outstanding_is_refused_and_nothing_changes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    await outgoing(client, ws, sup, "600.00", vendor_bill_id=bill["id"], record=True)
    before = await get_bill(client, ws, bill)
    draft = await outgoing(client, ws, sup, "400.01", vendor_bill_id=bill["id"])

    body = problem(
        await transition(client, ws, draft, "recorded"), 409, "payment_exceeds_outstanding"
    )
    assert "400.00" in body["detail"]
    after = await get_bill(client, ws, bill)
    assert (balance(after), after["version"]) == (balance(before), before["version"])
    unchanged = await get_payment(client, ws, draft)
    assert (unchanged["status"], unchanged["version"], unchanged["recorded_at"]) == (
        "drafted",
        draft["version"],
        None,
    )

    # Recording at once on create: refused, and no payment is left behind.
    r = await client.post(
        OUTGOING,
        json={
            "payee_party_id": sup,
            "amount": "1000.00",
            "currency": "USD",
            "payment_date": "2026-11-28",
            "vendor_bill_id": bill["id"],
            "record": True,
        },
        headers=ws.headers(),
    )
    problem(r, 409, "payment_exceeds_outstanding")
    listed = ok(await client.get(OUTGOING, params={"payee_party_id": sup}, headers=ws.headers()))
    assert len(listed["items"]) == 2
    assert balance(await get_bill(client, ws, bill)) == balance(before)

    # Exactly the outstanding pays the bill.
    exact = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"])
    await record(client, ws, exact)
    assert balance(await get_bill(client, ws, bill)) == ("paid", "1000.0000", "0.0000")
    # A paid bill takes no more payments.
    late = await outgoing(client, ws, sup, "0.01", vendor_bill_id=bill["id"], code=409)
    assert late["details"]["code"] == "vendor_bill_not_payable"
    problem(await transition(client, ws, draft, "recorded"), 409, "vendor_bill_not_payable")


# ---------------------------------------------------------------- AC3


async def test_ac3_cancelling_recorded_payments_reverses_them(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    first = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"], record=True)
    second = await outgoing(client, ws, sup, "600.00", vendor_bill_id=bill["id"], record=True)
    assert balance(await get_bill(client, ws, bill)) == ("paid", "1000.0000", "0.0000")

    # Cancelling the second of two payments: partly paid.
    await cancel(client, ws, second)
    assert balance(await get_bill(client, ws, bill)) == ("partially_paid", "400.0000", "600.0000")
    await cancel(client, ws, first)
    assert balance(await get_bill(client, ws, bill)) == ("approved", "0.0000", "1000.0000")

    events = await bill_events(ws, bill)
    assert [e.type for e in events] == [
        "vendor_bill.settled",
        "vendor_bill.settled",
        "vendor_bill.settlement_reversed",
        "vendor_bill.settlement_reversed",
    ]
    assert [(e.payload["payment_id"], e.payload["status"]) for e in events[2:]] == [
        (second["id"], "partially_paid"),
        (first["id"], "approved"),
    ]
    audit = await bill_audit(ws, bill)
    assert audit[-1].changes["settled_amount"] == {"from": "400.0000", "to": "0.0000"}

    # Cancelling a draft touches no bill.
    draft = await outgoing(client, ws, sup, "100.00", vendor_bill_id=bill["id"])
    await cancel(client, ws, draft)
    assert balance(await get_bill(client, ws, bill)) == ("approved", "0.0000", "1000.0000")
    assert len(await bill_events(ws, bill)) == 4


async def test_ac3_cancelling_a_cancelled_linked_payment_again_changes_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    first = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"], record=True)
    second = await outgoing(client, ws, sup, "100.00", vendor_bill_id=bill["id"], record=True)
    cancelled = await cancel(client, ws, second)
    assert cancelled["status"] == "cancelled"
    before = await get_bill(client, ws, bill)
    assert balance(before) == ("partially_paid", "400.0000", "600.0000")
    events_before = len(await bill_events(ws, bill))
    audit_before = len(await bill_audit(ws, bill))

    # Again, with the ETag it was cancelled with and with its new one: 409, never a 2nd reversal.
    for stale_or_fresh in (second, cancelled):
        problem(
            await transition(client, ws, stale_or_fresh, "cancelled", "Bank returned it again"),
            409,
            "outgoing_payment_cancelled",
        )
        after = await get_bill(client, ws, bill)
        assert (balance(after), after["version"]) == (balance(before), before["version"])
        assert len(await bill_events(ws, bill)) == events_before
        assert len(await bill_audit(ws, bill)) == audit_before
    # The other payment still holds its settlement.
    assert (await get_payment(client, ws, first))["status"] == "recorded"


async def test_reversing_more_than_the_bill_holds_is_a_coded_409(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Unreachable while the cancel/archive guard holds: force the inconsistency in the database
    # and check the reversal answers a coded 409 instead of breaking the bill's CHECKs.
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    p = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"], record=True)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(VendorBill)
            .where(VendorBill.id == uuid.UUID(bill["id"]))
            .values(
                status="approved",
                settled_amount=Decimal("0"),
                outstanding_amount=Decimal("1000.00"),
            )
        )
    body = problem(
        await transition(client, ws, p, "cancelled", "Bank returned the transfer"),
        409,
        "vendor_bill_settlement_mismatch",
    )
    assert body["details"]["status"] == "approved"
    assert (await get_payment(client, ws, p))["status"] == "recorded"
    assert balance(await get_bill(client, ws, bill)) == ("approved", "0.0000", "1000.0000")


# ---------------------------------------------------------------- AC4


async def test_ac4_link_validation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    other_sup = await supplier(client, ws)
    approved = await service_bill(client, ws, sup, "1000.00")

    # Another workspace's bill: 404, on create and on edit.
    foreign_sup = await supplier(client, other_ws)
    foreign = await service_bill(client, other_ws, foreign_sup, "1000.00")
    r = await client.post(
        OUTGOING,
        json={
            "payee_party_id": sup,
            "amount": "10.00",
            "currency": "USD",
            "payment_date": "2026-11-28",
            "vendor_bill_id": foreign["id"],
        },
        headers=ws.headers(),
    )
    problem(r, 404, "vendor_bill_not_found")
    p = await outgoing(client, ws, sup, "10.00")
    r = await client.patch(
        f"{OUTGOING}/{p['id']}",
        json={"vendor_bill_id": foreign["id"]},
        headers=if_match(ws.headers(), p["version"]),
    )
    problem(r, 404, "vendor_bill_not_found")
    assert balance(await get_bill(client, other_ws, foreign)) == ("approved", "0.0000", "1000.0000")

    # A draft or cancelled bill: 409.
    draft_bill = await service_bill(client, ws, sup, approve=False)
    body = await outgoing(client, ws, sup, "10.00", vendor_bill_id=draft_bill["id"], code=409)
    assert body["details"] == {"code": "vendor_bill_not_payable", "status": "draft"}
    cancelled = await service_bill(client, ws, sup)
    await move_bill(client, ws, cancelled, "cancelled", "Duplicate of another bill")
    body = await outgoing(client, ws, sup, "10.00", vendor_bill_id=cancelled["id"], code=409)
    assert body["details"]["code"] == "vendor_bill_not_payable"

    # Another payee: 422; another currency: 422.
    body = await outgoing(client, ws, other_sup, "10.00", vendor_bill_id=approved["id"], code=422)
    assert body["details"]["code"] == "vendor_bill_wrong_party"
    body = await outgoing(
        client, ws, sup, "10.00", currency="EUR", vendor_bill_id=approved["id"], code=422
    )
    assert body["details"] == {"code": "vendor_bill_currency_mismatch", "currency": "USD"}

    # A draft is linked, re-pointed and unlinked by PATCH, each checked.
    linked = ok(
        await client.patch(
            f"{OUTGOING}/{p['id']}",
            json={"vendor_bill_id": approved["id"]},
            headers=if_match(ws.headers(), p["version"]),
        )
    )
    assert (linked["vendor_bill_id"], linked["vendor_bill_number"]) == (
        approved["id"],
        approved["supplier_bill_number"],
    )
    r = await client.patch(
        f"{OUTGOING}/{p['id']}",
        json={"payee_party_id": other_sup},
        headers=if_match(ws.headers(), linked["version"]),
    )
    problem(r, 422, "vendor_bill_wrong_party")
    unlinked = ok(
        await client.patch(
            f"{OUTGOING}/{p['id']}",
            json={"vendor_bill_id": None},
            headers=if_match(ws.headers(), linked["version"]),
        )
    )
    assert (unlinked["vendor_bill_id"], unlinked["vendor_bill_number"]) == (None, None)

    # The link is checked again when the payment is recorded: the bill was cancelled meanwhile.
    later = await service_bill(client, ws, sup)
    pending = await outgoing(client, ws, sup, "10.00", vendor_bill_id=later["id"])
    await move_bill(client, ws, later, "cancelled", "Supplier withdrew the bill")
    problem(await transition(client, ws, pending, "recorded"), 409, "vendor_bill_not_payable")

    # Once recorded, the link can't change (the existing `outgoing_payment_locked`).
    recorded = await outgoing(client, ws, sup, "10.00", vendor_bill_id=approved["id"], record=True)
    r = await client.patch(
        f"{OUTGOING}/{recorded['id']}",
        json={"vendor_bill_id": None},
        headers=if_match(ws.headers(), recorded["version"]),
    )
    problem(r, 409, "outgoing_payment_locked")


# ---------------------------------------------------------------- AC5


async def test_ac5_a_bill_with_recorded_payments_cant_be_cancelled_or_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    p = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"], record=True)
    settled = await get_bill(client, ws, bill)
    url = f"{BILLS}/{bill['id']}"

    r = await client.post(
        f"{url}/transitions",
        json={"to": "cancelled", "reason": "Wrong supplier"},
        headers=if_match(ws.headers(), settled["version"]),
    )
    problem(r, 409, "vendor_bill_has_payments")
    # Status before version: a stale ETag still gets the meaningful 409.
    r = await client.post(
        f"{url}/transitions",
        json={"to": "cancelled", "reason": "Wrong supplier"},
        headers=if_match(ws.headers(), bill["version"]),
    )
    problem(r, 409, "vendor_bill_has_payments")
    problem(
        await client.delete(url, headers=if_match(ws.headers(), settled["version"])),
        409,
        "vendor_bill_has_payments",
    )
    problem(
        await client.delete(url, headers=if_match(ws.headers(), bill["version"])),
        409,
        "vendor_bill_has_payments",
    )
    assert balance(await get_bill(client, ws, bill)) == balance(settled)

    # Cancel the payment: the bill is approved again and can be cancelled.
    await cancel(client, ws, p)
    reopened = await get_bill(client, ws, bill)
    assert balance(reopened) == ("approved", "0.0000", "1000.0000")
    done = await move_bill(client, ws, reopened, "cancelled", "Wrong supplier")
    assert done["status"] == "cancelled"


# ---------------------------------------------------------------- AC6


def _service(s: Any, c: TenantContext, numbering: Any) -> OutgoingPaymentService:
    return OutgoingPaymentService(
        c,
        OutgoingPaymentRepository(s),
        PurchaseOrderRepository(s),
        PaymentLookups.on(s),
        numbering,
        costs_visible=True,
    )


async def test_ac6_two_concurrent_recordings_serialise_on_the_bill_lock(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    p1 = await outgoing(client, ws, sup, "600.00", vendor_bill_id=bill["id"])
    p2 = await outgoing(client, ws, sup, "600.00", vendor_bill_id=bill["id"])
    c = ctx(ws)
    to_record = OutgoingPaymentTransitionRequest(to=OutgoingPaymentTransition.RECORDED)
    first_holds_lock = asyncio.Event()
    release_first = asyncio.Event()

    async def first() -> None:
        async with tenant_session(c, ws.sessions) as s:
            svc = _service(s, c, await get_numbering_service(s, c))
            await svc.transition(uuid.UUID(p1["id"]), to_record, expected_version=p1["version"])
            first_holds_lock.set()
            await release_first.wait()  # commit only once the second is waiting

    async def second() -> None:
        await first_holds_lock.wait()
        async with tenant_session(c, ws.sessions) as s:
            svc = _service(s, c, await get_numbering_service(s, c))
            await svc.transition(uuid.UUID(p2["id"]), to_record, expected_version=p2["version"])

    t1 = asyncio.create_task(first())
    t2 = asyncio.create_task(second())
    await asyncio.wait_for(first_holds_lock.wait(), timeout=30)
    await asyncio.sleep(1.0)
    # The second recording waits on the bill's row lock held by the first transaction.
    assert not t2.done()
    release_first.set()
    await asyncio.wait_for(t1, timeout=30)
    with pytest.raises(ConflictError) as raised:
        await asyncio.wait_for(t2, timeout=30)
    assert raised.value.details == {"code": "payment_exceeds_outstanding"}

    assert balance(await get_bill(client, ws, bill)) == ("partially_paid", "600.0000", "400.0000")
    assert (await get_payment(client, ws, p1))["status"] == "recorded"
    assert (await get_payment(client, ws, p2))["status"] == "drafted"


# ---------------------------------------------------------------- AC7


async def test_ac7_payments_without_a_bill_behave_as_before(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    p = await outgoing(client, ws, sup, "5000.00", bill_reference=bill["supplier_bill_number"])
    assert (p["vendor_bill_id"], p["vendor_bill_number"]) == (None, None)
    recorded = await record(client, ws, p)
    assert (recorded["status"], recorded["vendor_bill_id"]) == ("recorded", None)
    await cancel(client, ws, recorded)
    # The free-text reference never settles anything.
    assert balance(await get_bill(client, ws, bill)) == ("approved", "0.0000", "1000.0000")
    assert await bill_events(ws, bill) == []


# ---------------------------------------------------------------- AC8


async def test_ac8_writes_need_finance_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    sup = await supplier(client, ws)
    bill = await service_bill(client, ws, sup, "1000.00")
    p = await outgoing(client, ws, sup, "400.00", vendor_bill_id=bill["id"])
    for role in (Role.OPERATIONS, Role.ADMIN, Role.VIEWER):
        headers = await ws.add_member(role)
        r = await client.post(
            OUTGOING,
            json={
                "payee_party_id": sup,
                "amount": "1.00",
                "currency": "USD",
                "payment_date": "2026-11-28",
                "vendor_bill_id": bill["id"],
                "record": True,
            },
            headers=headers,
        )
        assert r.status_code == 403, (role, r.text)
        r = await client.post(
            f"{OUTGOING}/{p['id']}/transitions",
            json={"to": "recorded"},
            headers=if_match(headers, p["version"]),
        )
        assert r.status_code == 403, (role, r.text)
    finance = await ws.add_member(Role.FINANCE)
    ok(
        await client.post(
            f"{OUTGOING}/{p['id']}/transitions",
            json={"to": "recorded"},
            headers=if_match(finance, p["version"]),
        )
    )
    assert balance(await get_bill(client, ws, bill)) == ("partially_paid", "400.0000", "600.0000")
