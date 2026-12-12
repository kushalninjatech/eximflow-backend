"""Commissions payable over HTTP (ADR 0411, #260): accruing on receipts (pro rata, idempotent) and
on finalising, per-unit and per-order amounts, credit notes and undone matches taking commission
back, settling through one drafted payment out that follows the payment (recorded, cancelled),
the settlement's validation, hidden amounts and tenant isolation. Synthetic data only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission_accrual import CommissionAccrualRepository
from app.services.commission_accrual_service import CommissionAccrualService
from tests.integration.conftest import Workspace
from tests.integration.money.support import OUTGOING
from tests.integration.payments.money_support import (
    allocate,
    ctx,
    finalize,
    get,
    note,
    scalar,
    undo,
)
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    SO,
    customer,
    if_match,
    invoice,
    ok,
    party,
    payment,
    sales_order,
)
from tests.integration.platform_access.support import create_role, member_with_role

COMMISSIONS = f"{API}/commissions"
AGREEMENTS = f"{API}/commission-agreements"

FINANCE_NO_COSTS: dict[str, Any] = {
    "name": "Finance without costs",
    "description": "Reads and writes money; never sees costs or margins.",
    "permissions": [
        "tenant:read",
        "master:read",
        "trade:read",
        "finance:read",
        "finance:write",
    ],
    "hidden_fields": [{"field_class": "cost"}, {"field_class": "margin"}],
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert body["details"]["code"] == code, body
    return body


async def representative(client: httpx.AsyncClient, ws: Workspace) -> str:
    return await party(client, ws, "Gulf Trade Reps Synthetic", ["agent"], country="AE")


async def agreement(
    client: httpx.AsyncClient, ws: Workspace, agent_id: str, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "agent_id": agent_id,
        "name": f"GCC {uuid.uuid4().hex[:4]}",
        "basis": "fob_value",
        "rate_pct": "2.5000",
        "earned_on": "payment_received",
        "valid_from": "2020-01-01",
        **kw,
    }
    return ok(await client.post(AGREEMENTS, json=body, headers=ws.headers()), 201)


async def agent_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    agent_id: str,
    *,
    customer_id: str | None = None,
    cif: bool = True,
    currency: str = "USD",
    agreement_id: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    """A confirmed order with the sales representative set. By default CIF USD 40,000: goods
    38,000 + freight 1,800 + insurance 200, so its FOB value is 38,000."""
    buyer = customer_id or await customer(client, ws)
    extra: dict[str, Any] = (
        {
            "incoterm": "CIF",
            "price": "38.0000",
            "freight_amount": "1800.00",
            "insurance_amount": "200.00",
        }
        if cif
        else {}
    )
    so = await sales_order(client, ws, buyer, currency=currency, **{**extra, **kw})
    r = await client.put(
        f"{SO}/{so['id']}/agent",
        json={"agent_id": agent_id, "commission_agreement_id": agreement_id},
        headers=if_match(ws.headers(), so["version"]),
    )
    return ok(r)


async def accruals(
    client: httpx.AsyncClient, ws: Workspace, headers: dict[str, str] | None = None, **params: Any
) -> list[dict[str, Any]]:
    r = await client.get(COMMISSIONS, params=params, headers=headers or ws.headers())
    items: list[dict[str, Any]] = ok(r)["items"]
    return items


async def summary(client: httpx.AsyncClient, ws: Workspace, **params: Any) -> list[dict[str, Any]]:
    r = await client.get(f"{COMMISSIONS}/summary", params=params, headers=ws.headers())
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return rows


async def summary_for(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    r = await client.get(f"{COMMISSIONS}/summary", headers=headers)
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return rows


async def replay(ws: Workspace, method: str, ref: str) -> None:
    """Deliver an event's work to the accrual service a second time (a redelivered event)."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        service = CommissionAccrualService(
            ctx(ws),
            CommissionAccrualRepository(s),
            AuditRepository(s),
            EventRepository(s),
        )
        await getattr(service, method)(uuid.UUID(ref))


async def paid(
    client: httpx.AsyncClient, ws: Workspace, inv: dict[str, Any], amount: str, **kw: Any
) -> dict[str, Any]:
    """A receipt of `amount` matched to the invoice; the payment after matching."""
    p = await payment(client, ws, amount, bank_reference=f"FT-{uuid.uuid4().hex[:8]}", **kw)
    result = await allocate(client, ws, p["id"], inv["id"], amount)
    paid_ = result["payment"]
    assert isinstance(paid_, dict)
    return paid_


def amounts(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(r["amount"] for r in rows)


# ---------------------------------------------------------------- AC1


async def test_ac1_payment_received_pro_rata_idempotent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    assert inv["total_amount"] == "40000.0000"
    assert await accruals(client, ws) == []  # nothing is earned until the buyer pays

    first = await paid(client, ws, inv, "20000.00")
    (one,) = await accruals(client, ws)
    assert (one["amount"], one["basis_amount"], one["currency"], one["status"]) == (
        "475.0000",
        "19000.0000",
        "USD",
        "accrued",
    )
    assert one["source_event"] == "payment_allocated"
    assert one["agent_id"] == agent
    assert one["agent_name"].startswith("Gulf Trade Reps Synthetic")
    assert one["order_ref"] == so["ref"]
    assert one["invoice_number"] == inv["ref"]
    assert one["invoice_id"] == inv["id"]
    assert one["outgoing_payment_id"] is None

    # The event delivered again accrues nothing more.
    await replay(ws, "on_receipt_matched", first["id"])
    assert len(await accruals(client, ws)) == 1

    await paid(client, ws, inv, "20000.00")
    rows = await accruals(client, ws)
    assert amounts(rows) == ["475.0000", "475.0000"]
    (total,) = await summary(client, ws)
    assert (total["agent_id"], total["currency"]) == (agent, "USD")
    assert (total["accrued"], total["in_settlement"], total["settled"]) == (
        "950.0000",
        "0.0000",
        "0.0000",
    )

    # Filters.
    assert len(await accruals(client, ws, agent_id=agent, status="accrued")) == 2
    assert await accruals(client, ws, status="settled") == []
    assert len(await accruals(client, ws, sales_order_id=so["id"])) == 2
    assert await accruals(client, ws, sales_order_id=str(uuid.uuid4())) == []
    page = ok(await client.get(COMMISSIONS, params={"limit": 1}, headers=ws.headers()))
    assert len(page["items"]) == 1
    assert page["next_cursor"] is not None


# ---------------------------------------------------------------- AC2


async def test_ac2_invoice_finalised_and_fixed_per_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    pct = await agreement(client, ws, agent, earned_on="invoice_finalised")
    on_invoice = await agreement(
        client,
        ws,
        agent,
        name="On the invoice",
        basis="invoice_value",
        earned_on="invoice_finalised",
    )
    fixed = await agreement(
        client,
        ws,
        agent,
        name="Per order",
        basis="fixed_per_order",
        rate_pct=None,
        amount="150.00",
        currency="USD",
        earned_on="invoice_finalised",
    )
    per_unit = await agreement(
        client,
        ws,
        agent,
        name="Per kilo",
        basis="fixed_per_unit",
        rate_pct=None,
        amount="0.0150",
        currency="USD",
        earned_on="invoice_finalised",
    )

    # The full commission accrues on finalising, on the FOB value.
    so = await agent_order(client, ws, agent, agreement_id=pct["id"])
    draft = await invoice(client, ws, so["id"], draft=True)
    assert await accruals(client, ws) == []  # a draft earns nothing
    issued = await finalize(client, ws, draft)
    (one,) = await accruals(client, ws)
    assert (one["amount"], one["basis_amount"], one["source_event"]) == (
        "950.0000",
        "38000.0000",
        "invoice_finalised",
    )
    assert one["invoice_number"] == issued["ref"]
    await replay(ws, "on_invoice_issued", issued["id"])
    assert len(await accruals(client, ws)) == 1

    # Invoice value as the basis: nothing is taken out for freight or insurance.
    so_value = await agent_order(client, ws, agent, agreement_id=on_invoice["id"])
    await invoice(client, ws, so_value["id"])
    (value,) = await accruals(client, ws, sales_order_id=so_value["id"])
    assert (value["amount"], value["basis_amount"]) == ("1000.0000", "40000.0000")

    # A fixed amount per order accrues once, on the order's first invoice.
    so2 = await agent_order(client, ws, agent, cif=False, agreement_id=fixed["id"])
    first = await invoice(client, ws, so2["id"], amount="4000.00")
    await invoice(client, ws, so2["id"], amount="4000.00")
    rows = await accruals(client, ws, sales_order_id=so2["id"])
    assert [(r["amount"], r["source_event"]) for r in rows] == [("150.0000", "order_first_invoice")]
    assert rows[0]["invoice_id"] == first["id"]

    # A fixed amount per unit: 0.0150 USD x 1,000 units on the whole order.
    so3 = await agent_order(client, ws, agent, cif=False, agreement_id=per_unit["id"])
    await invoice(client, ws, so3["id"])
    (unit,) = await accruals(client, ws, sales_order_id=so3["id"])
    assert (unit["amount"], unit["basis_amount"]) == ("15.0000", "1000.0000")


# ---------------------------------------------------------------- AC3


async def test_ac3_credit_note_reverses(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent, earned_on="invoice_finalised")
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    (full,) = await accruals(client, ws)
    assert full["amount"] == "950.0000"

    credit = await note(client, ws, inv["id"], "credit", "10000.00")
    rows = await accruals(client, ws)
    assert amounts(rows) == ["-237.5000", "950.0000"]
    negative = next(r for r in rows if r["amount"].startswith("-"))
    assert (negative["basis_amount"], negative["source_event"], negative["status"]) == (
        "-9500.0000",
        "credit_note",
        "accrued",
    )
    # #1032: the take-back names its credit note; the earning it reduces names none.
    assert negative["reversed_by_note_id"] == credit["id"]
    assert negative["reversed_by_note_number"] == credit["ref"]
    earning = next(r for r in rows if r["id"] == full["id"])
    assert earning["reversed_by_note_id"] is None
    assert earning["reversed_by_note_number"] is None
    (total,) = await summary(client, ws)
    assert total["accrued"] == "712.5000"
    await replay(ws, "on_credit_note", credit["id"])
    assert len(await accruals(client, ws)) == 2
    # A debit note earns and takes back nothing.
    await note(client, ws, inv["id"], "debit", "500.00")
    assert len(await accruals(client, ws)) == 2


async def test_ac3_an_undone_match_takes_its_commission_back(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    p = await paid(client, ws, inv, "20000.00")
    (allocation,) = p["allocations"]
    # A credit note covers unpaid money, which has earned nothing: no negative accrual.
    await note(client, ws, inv["id"], "credit", "10000.00")
    assert amounts(await accruals(client, ws)) == ["475.0000"]

    await undo(client, ws, p, allocation["id"], reason="Matched to the wrong invoice")
    rows = await accruals(client, ws)
    assert amounts(rows) == ["-475.0000", "475.0000"]
    assert {r["source_event"] for r in rows} == {"payment_allocated", "allocation_reversed"}
    (total,) = await summary(client, ws)
    assert total["accrued"] == "0.0000"


# ---------------------------------------------------------------- AC4


async def test_ac4_settle_via_outgoing_payment(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    await paid(client, ws, inv, "20000.00")
    await paid(client, ws, inv, "20000.00")
    ids = [a["id"] for a in await accruals(client, ws)]
    assert len(ids) == 2

    url = f"{COMMISSIONS}/settle"
    key = {**ws.headers(), "Idempotency-Key": f"settle-{uuid.uuid4().hex}"}
    r = await client.post(url, json={"accrual_ids": ids}, headers=key)
    settled = ok(r, 201)
    assert {a["status"] for a in settled["accruals"]} == {"in_settlement"}
    assert {a["outgoing_payment_id"] for a in settled["accruals"]} == {
        settled["outgoing_payment_id"]
    }
    pay = ok(await client.get(f"{OUTGOING}/{settled['outgoing_payment_id']}", headers=ws.headers()))
    assert (pay["status"], pay["kind"], pay["payee_party_id"]) == ("drafted", "payment", agent)
    assert (pay["amount"], pay["currency"]) == ("950.0000", "USD")
    assert (
        await scalar(
            ws,
            "SELECT purpose FROM outgoing_payments WHERE id = :id",
            id=settled["outgoing_payment_id"],
        )
        == "commission"
    )
    # The same request again is the same answer, not a second payment.
    again = ok(await client.post(url, json={"accrual_ids": ids}, headers=key), 201)
    assert again["outgoing_payment_id"] == settled["outgoing_payment_id"]
    count = await scalar(ws, "SELECT count(*) FROM outgoing_payments WHERE purpose = 'commission'")
    assert count == 1
    (total,) = await summary(client, ws)
    assert (total["accrued"], total["in_settlement"], total["settled"]) == (
        "0.0000",
        "950.0000",
        "0.0000",
    )

    # Recording the payment settles the items.
    recorded = ok(
        await client.post(
            f"{OUTGOING}/{pay['id']}/transitions",
            json={"to": "recorded"},
            headers=if_match(ws.headers(), pay["version"]),
        )
    )
    assert recorded["status"] == "recorded"
    rows = await accruals(client, ws)
    assert {r["status"] for r in rows} == {"settled"}
    (total,) = await summary(client, ws, agent_id=agent)
    assert (total["accrued"], total["settled"]) == ("0.0000", "950.0000")

    # Cancelling even a recorded payment makes the commission owed again.
    cancelled = ok(
        await client.post(
            f"{OUTGOING}/{pay['id']}/transitions",
            json={"to": "cancelled", "reason": "Bank returned the transfer"},
            headers=if_match(ws.headers(), recorded["version"]),
        )
    )
    assert cancelled["status"] == "cancelled"
    rows = await accruals(client, ws)
    assert {(r["status"], r["outgoing_payment_id"]) for r in rows} == {("accrued", None)}


async def test_ac4_cancelling_a_drafted_settlement_frees_the_accruals(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    await paid(client, ws, inv, "10000.00")
    (row,) = await accruals(client, ws)
    settled = ok(
        await client.post(
            f"{COMMISSIONS}/settle", json={"accrual_ids": [row["id"]]}, headers=ws.headers()
        ),
        201,
    )
    pay = ok(await client.get(f"{OUTGOING}/{settled['outgoing_payment_id']}", headers=ws.headers()))
    ok(
        await client.post(
            f"{OUTGOING}/{pay['id']}/transitions",
            json={"to": "cancelled", "reason": "Raised by mistake"},
            headers=if_match(ws.headers(), pay["version"]),
        )
    )
    (freed,) = await accruals(client, ws)
    assert (freed["status"], freed["outgoing_payment_id"]) == ("accrued", None)
    # And it can be settled again, on a new payment.
    second = ok(
        await client.post(
            f"{COMMISSIONS}/settle", json={"accrual_ids": [row["id"]]}, headers=ws.headers()
        ),
        201,
    )
    assert second["outgoing_payment_id"] != settled["outgoing_payment_id"]


# ---------------------------------------------------------------- AC5


async def test_ac5_settlement_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    usd = await agent_order(client, ws, agent)
    usd_inv = await invoice(client, ws, usd["id"])
    paid_usd = await paid(client, ws, usd_inv, "20000.00")
    eur = await agent_order(client, ws, agent, currency="EUR", cif=False)
    eur_inv = await invoice(client, ws, eur["id"])
    await paid(client, ws, eur_inv, "1000.00", currency="EUR")
    other = await representative(client, ws)
    await agreement(client, ws, other)
    theirs = await agent_order(client, ws, other)
    their_inv = await invoice(client, ws, theirs["id"])
    await paid(client, ws, their_inv, "20000.00")

    by_order = {r["sales_order_id"]: r for r in await accruals(client, ws)}
    usd_row, eur_row, their_row = by_order[usd["id"]], by_order[eur["id"]], by_order[theirs["id"]]
    url = f"{COMMISSIONS}/settle"

    def post(*ids: str) -> Any:
        return client.post(url, json={"accrual_ids": list(ids)}, headers=ws.headers())

    problem(await post(usd_row["id"], eur_row["id"]), 422, "currency_mismatch")
    problem(await post(usd_row["id"], their_row["id"]), 422, "agent_mismatch")
    problem(await post(str(uuid.uuid4())), 404, "accrual_not_found")
    r = await client.post(url, json={"accrual_ids": []}, headers=ws.headers())
    assert r.status_code == 422
    # Nothing was changed by the refusals.
    assert {r["status"] for r in await accruals(client, ws)} == {"accrued"}

    ok(await post(usd_row["id"]), 201)
    body = problem(await post(usd_row["id"]), 409, "accrual_not_settleable")
    assert body["details"]["accrual_ids"] == [usd_row["id"]]
    problem(await post(usd_row["id"], eur_row["id"]), 409, "accrual_not_settleable")

    # Commission that nets to nothing has nothing to pay.
    (allocation,) = paid_usd["allocations"]
    await undo(client, ws, paid_usd, allocation["id"], reason="Wrong invoice")
    reversal = next(
        r for r in await accruals(client, ws, sales_order_id=usd["id"]) if r["amount"][0] == "-"
    )
    problem(await post(reversal["id"]), 422, "settlement_not_positive")


# ---------------------------------------------------------------- AC6


async def test_ac6_hidden_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    await paid(client, ws, inv, "20000.00")
    (row,) = await accruals(client, ws)
    settle = f"{COMMISSIONS}/settle"

    # No finance permissions: no access at all.
    for headers in (await ws.add_member(Role.SALES), await ws.add_member(Role.VIEWER)):
        problem(await client.get(COMMISSIONS, headers=headers), 403)
        problem(await client.get(f"{COMMISSIONS}/summary", headers=headers), 403)
        problem(await client.post(settle, json={"accrual_ids": [row["id"]]}, headers=headers), 403)
    # An administrator reads but doesn't move money.
    admin = await ws.add_member(Role.ADMIN)
    assert (await accruals(client, ws, headers=admin))[0]["amount"] == "475.0000"
    problem(await client.post(settle, json={"accrual_ids": [row["id"]]}, headers=admin), 403)

    # A role that hides costs and margins reads with amounts hidden and can't settle.
    hidden = await member_with_role(
        client, ws, await create_role(client, ws, FINANCE_NO_COSTS), base=Role.VIEWER
    )
    (seen,) = await accruals(client, ws, headers=hidden)
    assert (seen["amount"], seen["basis_amount"], seen["costs_visible"]) == (None, None, False)
    assert (seen["id"], seen["status"], seen["currency"]) == (row["id"], "accrued", "USD")
    (hidden_total,) = await summary_for(client, hidden)
    assert (hidden_total["accrued"], hidden_total["settled"]) == (None, None)
    problem(
        await client.post(settle, json={"accrual_ids": [row["id"]]}, headers=hidden),
        403,
        "costs_hidden",
    )
    assert (await accruals(client, ws))[0]["status"] == "accrued"

    # Finance sees the amounts and can settle.
    finance = await ws.add_member(Role.FINANCE)
    assert (await accruals(client, ws, headers=finance))[0]["amount"] == "475.0000"

    # Another workspace sees none of it and can't settle it.
    assert await accruals(client, other_ws) == []
    assert await summary(client, other_ws) == []
    problem(
        await client.post(settle, json={"accrual_ids": [row["id"]]}, headers=other_ws.headers()),
        404,
        "accrual_not_found",
    )
    assert (await accruals(client, ws))[0]["status"] == "accrued"
    assert Decimal((await accruals(client, ws))[0]["amount"]) == Decimal("475")


# ---------------------------------------------------------------- review fixes


async def _drafted_settlement(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, Any]]:
    agent = await representative(client, ws)
    await agreement(client, ws, agent)
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    await paid(client, ws, inv, "20000.00")
    (row,) = await accruals(client, ws)
    settled = ok(
        await client.post(
            f"{COMMISSIONS}/settle", json={"accrual_ids": [row["id"]]}, headers=ws.headers()
        ),
        201,
    )
    pay = ok(await client.get(f"{OUTGOING}/{settled['outgoing_payment_id']}", headers=ws.headers()))
    return row, pay


async def test_editing_the_drafted_payment_releases_the_accruals(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    row, pay = await _drafted_settlement(client, ws)
    ok(
        await client.patch(
            f"{OUTGOING}/{pay['id']}",
            json={"amount": "400.00"},
            headers=if_match(ws.headers(), pay["version"]),
        )
    )
    (freed,) = await accruals(client, ws)
    assert (freed["id"], freed["status"], freed["outgoing_payment_id"]) == (
        row["id"],
        "accrued",
        None,
    )


async def test_recording_a_payment_that_no_longer_matches_does_not_settle(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    row, pay = await _drafted_settlement(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE outgoing_payments SET amount = 400 WHERE id = :id"), {"id": pay["id"]}
        )
    recorded = ok(
        await client.post(
            f"{OUTGOING}/{pay['id']}/transitions",
            json={"to": "recorded"},
            headers=if_match(ws.headers(), pay["version"]),
        )
    )
    assert recorded["status"] == "recorded"
    (freed,) = await accruals(client, ws)
    assert (freed["id"], freed["status"], freed["outgoing_payment_id"]) == (
        row["id"],
        "accrued",
        None,
    )


async def test_changing_and_cancelling_a_credit_note_follow_through_to_the_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    await agreement(client, ws, agent, earned_on="invoice_finalised")
    so = await agent_order(client, ws, agent)
    inv = await invoice(client, ws, so["id"])
    credit = await note(client, ws, inv["id"], "credit", "10000.00")
    assert (await summary(client, ws))[0]["accrued"] == "712.5000"

    url = f"{INVOICES}/{inv['id']}/notes/{credit['id']}"
    changed = ok(
        await client.patch(
            url, json={"amount": "20000.00"}, headers=if_match(ws.headers(), credit["version"])
        )
    )
    assert (await summary(client, ws))[0]["accrued"] == "475.0000"
    # The same event again books nothing more.
    await replay(ws, "on_credit_note", credit["id"])
    assert (await summary(client, ws))[0]["accrued"] == "475.0000"

    ok(
        await client.patch(
            url,
            json={"status": "cancelled", "cancel_reason": "Issued in error"},
            headers=if_match(ws.headers(), changed["version"]),
        )
    )
    assert (await summary(client, ws))[0]["accrued"] == "950.0000"

    current = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    ok(
        await client.post(
            f"{INVOICES}/{inv['id']}/transitions",
            json={"to": "cancelled", "reason": "Raised for the wrong buyer"},
            headers=if_match(ws.headers(), current["version"]),
        )
    )
    (total,) = await summary(client, ws)
    assert total["accrued"] == "0.0000"


async def test_a_fee_per_order_is_earned_again_after_its_invoice_is_cancelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    fixed = await agreement(
        client,
        ws,
        agent,
        basis="fixed_per_order",
        rate_pct=None,
        amount="150.00",
        currency="USD",
        earned_on="invoice_finalised",
    )
    so = await agent_order(client, ws, agent, cif=False, agreement_id=fixed["id"])
    first = await invoice(client, ws, so["id"], amount="4000.00")
    ok(
        await client.post(
            f"{INVOICES}/{first['id']}/transitions",
            json={"to": "cancelled", "reason": "Wrong amount"},
            headers=if_match(ws.headers(), first["version"]),
        )
    )
    assert (await summary(client, ws))[0]["accrued"] == "0.0000"
    second = await invoice(client, ws, so["id"], amount="4000.00")
    await invoice(client, ws, so["id"], amount="4000.00")
    assert (await summary(client, ws))[0]["accrued"] == "150.0000"
    live = [r for r in await accruals(client, ws) if r["source_event"] == "order_first_invoice"]
    assert {r["invoice_id"] for r in live} == {first["id"], second["id"]}


async def test_a_fee_per_order_on_receipt_is_taken_back_with_its_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    agent = await representative(client, ws)
    fixed = await agreement(
        client,
        ws,
        agent,
        basis="fixed_per_order",
        rate_pct=None,
        amount="150.00",
        currency="USD",
        earned_on="payment_received",
    )
    so = await agent_order(client, ws, agent, cif=False, agreement_id=fixed["id"])
    inv = await invoice(client, ws, so["id"])
    p1 = await paid(client, ws, inv, "1000.00")
    await paid(client, ws, inv, "1000.00")
    (fee,) = await accruals(client, ws)
    assert (fee["amount"], fee["source_event"]) == ("150.0000", "order_first_invoice")

    (allocation,) = p1["allocations"]
    await undo(client, ws, p1, allocation["id"], reason="Wrong invoice")
    assert (await summary(client, ws))[0]["accrued"] == "0.0000"
    # The next receipt matched to the order earns the fee again, once.
    await paid(client, ws, inv, "1000.00")
    assert (await summary(client, ws))[0]["accrued"] == "150.0000"
