"""masters-ext with the build-3 modules (ADRs 0130, 0132, 0136): the hard confirmation guards run
before the credit check, and the records those modules added belong to an entity like every
transactional record."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    default_entity,
    dubai_entity,
    member_headers,
    ok,
    problem,
)
from tests.integration.money.support import outgoing, receipt_as_advance, supplier
from tests.integration.orders_support import (
    QT,
    SO,
    Master,
    create_quotation,
    line,
    master,
    transition,
)
from tests.integration.payments.support import customer as payments_customer
from tests.integration.payments.support import sales_order as payments_sales_order


async def _pi_order(client: httpx.AsyncClient, ws: Workspace, m: Master) -> dict[str, Any]:
    """A quotation sent and accepted: a sales order with its PI, not yet confirmed (USD 1,250)."""
    q = await create_quotation(client, ws, m.customer, [line(m.acetone, "1000", "1.2500")])
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept", json={"payment_method": "advance"}, headers=ws.headers()
        ),
        201,
    )
    return dict(accepted["sales_order"])


async def _tight_limit(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> None:
    rate = {
        "base": "USD",
        "quote": "INR",
        "rate": "80.0000",
        "rate_date": clock.now().date().isoformat(),
    }
    await ok(await client.post(f"{API}/fx-rates", json=rate, headers=ws.headers()), 201)
    await ok(
        await client.post(
            f"{API}/parties/{party_id}/credit-limits",
            json={"amount": "100", "currency": "USD"},
            headers=ws.headers(),
        ),
        201,
    )


async def _po_with_a_lower_price(
    client: httpx.AsyncClient, ws: Workspace, m: Master, order: dict[str, Any]
) -> dict[str, Any]:
    body = {
        "po_number": f"RC-PO-{uuid.uuid4().hex[:4]}",
        "po_date": "2026-12-01",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [
            {
                "description": "Acetone",
                "product_id": m.acetone,
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "1.20",
            }
        ],
        "total_amount": "1200.00",
    }
    po = await ok(
        await client.post(f"{SO}/{order['id']}/buyer-pos", json=body, headers=ws.headers()), 201
    )
    assert po["summary"]["can_confirm"] is False
    return po


async def _holds(ws: Workspace, sales_order_id: str) -> list[str]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        rows = await s.execute(
            text("SELECT status FROM sales_order_credit_holds WHERE sales_order_id = :so"),
            {"so": sales_order_id},
        )
        return [str(r[0]) for r in rows]


async def test_undecided_po_differences_over_the_limit_answer_409_without_a_hold(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await master(client, ws)
    await _tight_limit(client, ws, m.customer)
    order = await _pi_order(client, ws, m)
    await _po_with_a_lower_price(client, ws, m, order)
    refused = await transition(client, ws, f"{SO}/{order['id']}", "confirmed")
    problem(refused, 409, "buyer_po_differences_open")
    assert await _holds(ws, order["id"]) == []
    unchanged = await ok(await client.get(f"{SO}/{order['id']}", headers=ws.headers()))
    assert unchanged["status"] == "pi_issued"
    assert unchanged["credit_hold"] is None


async def test_approving_credit_with_undecided_differences_answers_409_and_keeps_the_hold(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await master(client, ws)
    await _tight_limit(client, ws, m.customer)
    order = await _pi_order(client, ws, m)
    held = await transition(client, ws, f"{SO}/{order['id']}", "confirmed")
    assert held.status_code == 202, held.text
    # The buyer's PO arrives with a lower price while the order waits for its credit approval.
    await _po_with_a_lower_price(client, ws, m, order)
    refused = await client.post(
        f"{SO}/{order['id']}/credit-approval",
        json={"decision": "approve"},
        headers=ws.headers(),
    )
    problem(refused, 409, "buyer_po_differences_open")
    assert await _holds(ws, order["id"]) == ["pending"]
    still = await ok(await client.get(f"{SO}/{order['id']}", headers=ws.headers()))
    assert still["status"] == "pi_issued"
    assert still["credit_hold"]["status"] == "pending"
    # Refusing the credit isn't a confirmation: the guards don't stand in its way.
    rejected = await ok(
        await client.post(
            f"{SO}/{order['id']}/credit-approval",
            json={"decision": "reject"},
            headers=ws.headers(),
        )
    )
    assert rejected["credit_hold"]["status"] == "rejected"


async def _lc_terms_sheet(client: httpx.AsyncClient, ws: Workspace, m: Master) -> str:
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "16000", "1.2500")],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1200.00",
        insurance_amount="40.00",
        payment_terms="100% by irrevocable LC at sight",
    )
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    ship_by = (date(2026, 12, 2) + timedelta(days=60)).isoformat()
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept",
            json={"payment_method": "lc_sight", "latest_ship_date": ship_by},
            headers=ws.headers(),
        ),
        201,
    )
    order = accepted["sales_order"]
    sheet = await ok(
        await client.post(f"{SO}/{order['id']}/lc-terms-sheets", json={}, headers=ws.headers()),
        201,
    )
    return f"{SO}/{order['id']}/lc-terms-sheets/{sheet['id']}"


async def test_records_of_the_build_3_modules_stay_inside_their_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Order advances, outgoing payments, samples, buyer POs and LC terms sheets get the entity of
    their parent (the default entity here): a member limited to it opens them, a member limited
    to another entity can't."""
    m = await master(client, ws)
    cust = await payments_customer(client, ws)
    so = await payments_sales_order(client, ws, cust)
    paid = await receipt_as_advance(client, ws, so["id"], "100.00")
    advance_url = f"{API}/advances/{paid['advances'][0]['id']}"
    payout = await outgoing(client, ws, await supplier(client, ws), "250.00")
    outgoing_url = f"{API}/outgoing-payments/{payout['id']}"
    sample = await ok(
        await client.post(
            f"{API}/samples",
            json={
                "customer_id": m.customer,
                "purpose": "Pre-order quality approval",
                "ship_to": "Rhein Chemie Synthetic, Werkstrasse 1, Hamburg",
                "lines": [
                    {
                        "product_id": m.acetone,
                        "description": "Acetone 99.5% sample",
                        "quantity": "2",
                        "unit": "KGM",
                    }
                ],
                "cost_currency": "INR",
                "goods_cost": "450.00",
            },
            headers=ws.headers(),
        ),
        201,
    )
    sample_url = f"{API}/samples/{sample['id']}"
    order = await _pi_order(client, ws, m)
    po = await _po_with_a_lower_price(client, ws, m, order)
    buyer_po_url = f"{SO}/{order['id']}/buyer-pos/{po['id']}"
    terms_url = await _lc_terms_sheet(client, ws, m)

    india = await default_entity(client, ws)
    dubai = await dubai_entity(client, ws)
    inside, inside_id = await member_headers(client, ws, Role.FINANCE)
    outside, outside_id = await member_headers(client, ws, Role.FINANCE)
    for member_id, entity in ((inside_id, india), (outside_id, dubai)):
        await ok(
            await client.put(
                f"{API}/workspace/members/{member_id}/entities",
                json={"entity_ids": [entity["id"]]},
                headers=ws.headers(),
            )
        )
    for url in (advance_url, outgoing_url, sample_url, buyer_po_url, terms_url):
        assert (await client.get(url, headers=inside)).status_code == 200, url
        assert (await client.get(url, headers=outside)).status_code == 404, url
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        for table in (
            "order_advances",
            "outgoing_payments",
            "samples",
            "buyer_purchase_orders",
            "lc_terms_sheets",
        ):
            entities = (await s.execute(text(f"SELECT DISTINCT entity_id FROM {table}"))).scalars()
            assert {str(e) for e in entities} == {india["id"]}, table
