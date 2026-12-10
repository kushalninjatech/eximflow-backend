"""Collections: reminders with escalating tone routed through Approvals (never sent or paid
automatically), collection timers, the shipment's overdue signal (frozen clock)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import ActorType
from app.core.payment_constants import TimerKind as PaymentTimerKind
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.timer_dispatch_service import FireReport, TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, handle_invoice_collection
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    invoice,
    ok,
    payment,
    post,
    receivable,
    sales_order,
    shipment,
)

APPROVALS = f"{API}/approvals"


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
async def _collections_desk_off(ws: Workspace) -> None:
    """The Collections desk is on by default (ADR 0456) and, with an active case on the invoice,
    proposes the reminders itself (#82); these tests cover the legacy timer path, desk off."""
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.COLLECTIONS_DESK)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def fire(ws: Workspace, at: datetime) -> FireReport:
    """Fire only collection timers: other modules (product indexing, follow-ups) schedule their
    own timers on the same records, and their handlers are tested in their own suites."""
    registry = TimerHandlerRegistry()
    registry.register(PaymentTimerKind.INVOICE_COLLECTION.value, handle_invoice_collection)
    with clock.frozen_at(at):
        return await TimerDispatchService(ws.sessions, registry).fire_due(_ctx(ws), now=at)


async def remind(
    client: httpx.AsyncClient, ws: Workspace, invoice_id: str, code: int = 201
) -> dict[str, Any]:
    return ok(await client.post(f"{INVOICES}/{invoice_id}/reminders", headers=ws.headers()), code)


async def approvals_of(ws: Workspace, action: str) -> list[tuple[str, str, str]]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT automation, action_type, status FROM approvals"
                    " WHERE action_type = :a ORDER BY created_at"
                ),
                {"a": action},
            )
        ).all()
    return [(r[0], r[1], r[2]) for r in rows]


async def test_reminder_goes_to_approvals(
    client: httpx.AsyncClient, ws: Workspace, frozen: None
) -> None:
    rec = await receivable(client, ws, issue_date="2026-10-01", payment_terms_days=30)
    out = await remind(client, ws, rec.invoice["id"])
    assert out["route"] == "require_approval"
    assert out["reminder"]["tone"] == "firm"  # 31 days late
    assert out["reminder"]["days_overdue"] == 31
    approval = ok(await client.get(f"{APPROVALS}/{out['approval_id']}", headers=ws.headers()))
    assert approval["automation"] == "collections"
    assert approval["action_type"] == "send_payment_reminder"
    assert approval["status"] == "pending"
    assert approval["recipient"]["party_id"] == rec.customer_id
    assert approval["channel"] == "email"
    assert rec.invoice["ref"] in approval["payload"]["subject"]
    assert "USD 12,450.00" in approval["payload"]["body"]
    assert "31 days" in approval["reasoning"]["trigger"]
    assert approval["never_automatic"] is False
    assert "agent" not in str(approval).lower()
    # Too soon for another one.
    again = await client.post(f"{INVOICES}/{rec.invoice['id']}/reminders", headers=ws.headers())
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "reminder_not_due"
    detail = ok(await client.get(f"{INVOICES}/{rec.invoice['id']}", headers=ws.headers()))
    assert [(r["tone"], r["approval_status"]) for r in detail["reminders"]] == [("firm", "pending")]
    summary = ok(await client.get(f"{PAYMENTS}/summary", headers=ws.headers()))
    assert summary["reminders_waiting"] == 1


async def test_rejected_reminder_does_not_count(
    client: httpx.AsyncClient, ws: Workspace, frozen: None
) -> None:
    rec = await receivable(client, ws, issue_date="2026-10-01", payment_terms_days=50)
    first = await remind(client, ws, rec.invoice["id"])
    assert first["reminder"]["tone"] == "friendly"  # 11 days late
    r = await client.post(
        f"{APPROVALS}/{first['approval_id']}/reject",
        json={"reason": "Spoke to them on the phone"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    second = await remind(client, ws, rec.invoice["id"])
    assert second["approval_id"] != first["approval_id"]
    assert second["reminder"]["tone"] == "friendly"


async def test_reminder_needs_open_invoice_contact_and_due_date(
    client: httpx.AsyncClient, ws: Workspace, frozen: None
) -> None:
    not_due = await receivable(client, ws)
    r = await client.post(f"{INVOICES}/{not_due.invoice['id']}/reminders", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "reminder_not_due"

    silent = await customer(client, ws, contact=False)
    so = await sales_order(client, ws, silent)
    inv = await invoice(client, ws, so["id"], issue_date="2026-10-01", payment_terms_days=30)
    r = await client.post(f"{INVOICES}/{inv['id']}/reminders", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "no_reminder_contact"

    paid = await receivable(client, ws, issue_date="2026-10-01", payment_terms_days=30)
    p = await payment(client, ws, "12450.00")
    await post(
        client,
        f"{PAYMENTS}/{p['id']}/allocate",
        {"lines": [{"invoice_id": paid.invoice["id"], "amount": "12450.00"}]},
        ws.headers(),
        200,
    )
    r = await client.post(f"{INVOICES}/{paid.invoice['id']}/reminders", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "invoice_settled"
    r = await client.post(
        f"{INVOICES}/00000000-0000-0000-0000-000000000000/reminders", headers=ws.headers()
    )
    assert r.status_code == 404


async def test_timers_escalate_and_flag_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    with clock.frozen_at(NOW):
        cust = await customer(client, ws)
        so = await sales_order(client, ws, cust)
        ship = await shipment(client, ws, cust, so["id"])
        inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    assert inv["due_date"] == "2026-12-31"
    # Other modules' timers due now (the new product's search index) run first.
    await fire(ws, NOW)

    # Courtesy note three days before the due date (09:00 in the tenant's zone).
    report = await fire(ws, datetime(2026, 12, 28, 12, 0, tzinfo=UTC))
    assert report.fired == 1
    # The first overdue reminder isn't held back by the courtesy note.
    report = await fire(ws, datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    assert report.fired == 1
    with clock.frozen_at(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)):
        detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
        shipment_now = ok(await client.get(f"{API}/shipments/{ship['id']}", headers=ws.headers()))
    assert [r["tone"] for r in detail["reminders"]] == ["courtesy", "friendly"]
    assert shipment_now["payment_overdue"] is True

    await fire(ws, datetime(2027, 1, 15, 12, 0, tzinfo=UTC))
    with clock.frozen_at(datetime(2027, 1, 15, 12, 0, tzinfo=UTC)):
        detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert [r["tone"] for r in detail["reminders"]] == ["courtesy", "friendly", "firm"]
    # Re-delivery of a fired timer is harmless (handlers are idempotent).
    assert (await fire(ws, datetime(2027, 1, 15, 13, 0, tzinfo=UTC))).fired == 0
    # Every reminder waits for a person; nothing moved money.
    reminders = await approvals_of(ws, "send_payment_reminder")
    assert reminders == [("collections", "send_payment_reminder", "pending")] * 3
    assert await approvals_of(ws, "move_money") == []

    with clock.frozen_at(datetime(2027, 1, 20, 12, 0, tzinfo=UTC)):
        p = await payment(client, ws, "12450.00", value_date="2027-01-20")
        await post(
            client,
            f"{PAYMENTS}/{p['id']}/allocate",
            {"lines": [{"invoice_id": inv["id"], "amount": "12450.00"}]},
            ws.headers(),
            200,
        )
        shipment_now = ok(await client.get(f"{API}/shipments/{ship['id']}", headers=ws.headers()))
    assert shipment_now["payment_overdue"] is False
    # The last step (45 days) was cancelled with the payment.
    assert (await fire(ws, datetime(2027, 2, 20, 12, 0, tzinfo=UTC))).fired == 0


async def test_reminders_can_be_turned_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    with clock.frozen_at(NOW):
        rec = await receivable(client, ws)
        r = await client.put(
            f"{PAYMENTS}/settings", json={"reminders_enabled": False}, headers=ws.headers()
        )
        assert r.status_code == 200
    await fire(ws, datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    with clock.frozen_at(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)):
        detail = ok(await client.get(f"{INVOICES}/{rec.invoice['id']}", headers=ws.headers()))
    assert detail["reminders"] == []
    assert detail["days_overdue"] == 1


async def test_collections_off_flags_overdue_and_a_person_reminds_by_hand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0080: with Collections off the timers still flag the shipment overdue (deterministic)
    but draft no reminder; the manual twin, a reminder a person asks for, still works."""
    with clock.frozen_at(NOW):
        cust = await customer(client, ws)
        so = await sales_order(client, ws, cust)
        ship = await shipment(client, ws, cust, so["id"])
        inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.COLLECTIONS)
    await fire(ws, NOW)
    assert (await fire(ws, datetime(2026, 12, 28, 12, 0, tzinfo=UTC))).fired == 1
    assert (await fire(ws, datetime(2027, 1, 1, 12, 0, tzinfo=UTC))).fired == 1
    with clock.frozen_at(datetime(2027, 1, 1, 12, 0, tzinfo=UTC)):
        detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
        shipment_now = ok(await client.get(f"{API}/shipments/{ship['id']}", headers=ws.headers()))
        assert detail["reminders"] == []
        assert shipment_now["payment_overdue"] is True
        assert await approvals_of(ws, "send_payment_reminder") == []
        out = await remind(client, ws, inv["id"])
    assert out["route"] == "require_approval"
    assert out["reminder"]["days_overdue"] == 1
    assert len(await approvals_of(ws, "send_payment_reminder")) == 1


async def test_payment_pattern_is_learned(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Three invoices each paid 4 days late → "Usually pays 4 days late"."""
    with clock.frozen_at(NOW):
        cust = await customer(client, ws)
        so = await sales_order(client, ws, cust, qty="10000")
        for due, paid in (
            ("2026-08-01", "2026-08-05"),
            ("2026-09-01", "2026-09-05"),
            ("2026-10-01", "2026-10-05"),
        ):
            inv = await invoice(
                client, ws, so["id"], amount="100.00", issue_date="2026-07-01", due_date=due
            )
            p = await payment(client, ws, "100.00", value_date=paid)
            await post(
                client,
                f"{PAYMENTS}/{p['id']}/allocate",
                {"lines": [{"invoice_id": inv["id"], "amount": "100.00"}]},
                ws.headers(),
                200,
            )
        open_inv = await invoice(client, ws, so["id"], amount="100.00", due_date="2026-12-20")
        detail = ok(await client.get(f"{INVOICES}/{open_inv['id']}", headers=ws.headers()))
        board = ok(
            await client.get(INVOICES, params={"group_by": "customer"}, headers=ws.headers())
        )
    assert detail["payment_pattern"]["label"] == "Usually pays 4 days late"
    assert detail["expected_payment_date"] == "2026-12-24"
    assert board["groups"][0]["payment_pattern"]["kind"] == "late"
