"""C5 close-out acceptance, AI off, over HTTP (ADR 0121-0123). Synthetic data.

A sales order takes a 30 % advance answering its proforma → the commercial invoice is booked at
the day's rate → the advance is applied to it → part of the rest arrives in another currency →
the realised FX gain is exactly receipt-in-base minus booked-in-base (the advance part has none)
→ a supplier advance is recorded against the purchase order → the owner dashboard agrees with
the records: cash, expected, order book, advances, alerts.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.money.support import (
    ADVANCES,
    DASHBOARD,
    OUTGOING,
    REALISED_FX,
    SO,
    apply,
    fx_rate,
    outgoing,
    purchase_order,
    receipt_as_advance,
    supplier,
)
from tests.integration.payments.money_support import AGEING
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    sales_order,
)

D = Decimal


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def amounts(figure: dict[str, Any]) -> list[tuple[str, str]]:
    return [(a["currency"], a["amount"]) for a in figure["amounts"]]


async def test_money_gaps_acceptance(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    # AI off for the whole workspace: every step below is the manual path.
    r = await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=h)
    assert r.status_code == 200, r.text

    # Rates the finance team records (base INR).
    await fx_rate(client, ws, "USD", "INR", "83.00", "2026-11-02", source="reference")
    await fx_rate(client, ws, "EUR", "USD", "1.08", "2026-11-24", source="bank")
    await fx_rate(client, ws, "EUR", "INR", "90.00", "2026-11-24", source="reference")
    await fx_rate(client, ws, "USD", "INR", "84.00", "2026-11-30", source="reference")

    # ------------------------------------------------------------ 1. order and its advance
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, advance_pct="30")  # USD 12,450.00, 30 % advance
    pi = await invoice(client, ws, so["id"], kind="proforma")
    assert (pi["kind"], pi["total_amount"]) == ("proforma", "3735.0000")
    receipt = await receipt_as_advance(
        client,
        ws,
        so["id"],
        "3735.00",
        value_date="2026-11-05",
        bank_reference="SYN-ADV-0418",
        proforma_invoice_id=pi["id"],
    )
    (adv,) = receipt["advances"]
    assert (adv["status"], adv["remaining_amount"]) == ("held", "3735.0000")
    assert ok(await client.get(f"{INVOICES}/{pi['id']}", headers=h))["status"] == "paid"

    # ------------------------------------------------------------ 2. invoice, booked at the day's rate
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-10")  # the whole order
    detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=h))
    assert (detail["total_amount"], detail["due_date"]) == ("12450.0000", "2026-12-10")
    assert (detail["booked_rate"]["rate"], detail["booked_rate"]["rate_date"]) == (
        "83.00000000",
        "2026-11-02",
    )

    # ------------------------------------------------------------ 3. the advance applied
    done = await apply(
        client,
        ws,
        adv["id"],
        [{"invoice_id": inv["id"], "amount": "3735.00"}],
        version=adv["version"],
    )
    assert done["advance"]["status"] == "applied"
    assert done["invoices"][0]["outstanding_amount"] == "8715.0000"
    assert done["realisation_ids"]  # India tracks the proceeds of the applied advance

    # ------------------------------------------------------------ 4. part receipt in EUR
    eur = await payment(
        client, ws, "4000.00", currency="EUR", value_date="2026-11-25", payer_party_id=cust
    )
    matched = ok(
        await client.post(
            f"{PAYMENTS}/{eur['id']}/allocate",
            json={"lines": [{"invoice_id": inv["id"], "amount": "4000.00"}]},
            headers=h,
        )
    )
    (line,) = matched["payment"]["allocations"]
    assert (line["invoice_amount"], line["fx_rate"]) == ("4320.0000", "1.08000000")
    assert matched["invoices"][0]["outstanding_amount"] == "4395.0000"

    # ------------------------------------------------------------ 5. realised FX
    fx = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=h))["realised_fx"]
    by_kind = {line["kind"]: line for line in fx["lines"]}
    assert set(by_kind) == {"advance", "receipt"}
    assert by_kind["advance"]["gain"] == "0.0000"
    received = by_kind["receipt"]
    # Booked: 4,320.00 USD x 83.00 = 358,560.00; realised: 4,000.00 EUR x 90.00 = 360,000.00.
    assert (received["booked_base"], received["realised_base"], received["gain"]) == (
        "358560.0000",
        "360000.0000",
        "1440.0000",
    )
    assert (received["booked_rate"]["basis"], received["realised_rate"]["rate_date"]) == (
        "stored",
        "2026-11-24",
    )
    assert fx["totals"]["net"] == "1440.0000"
    eur_fx = ok(await client.get(f"{PAYMENTS}/{eur['id']}", headers=h))["realised_fx"]
    assert eur_fx["totals"]["net"] == "1440.0000"
    summary = ok(
        await client.get(
            REALISED_FX,
            params={"date_from": "2026-11-01", "date_to": "2026-11-30", "group_by": "month"},
            headers=h,
        )
    )
    assert [(g["key"], g["totals"]["net"], g["totals"]["count"]) for g in summary["groups"]] == [
        ("2026-11", "1440.0000", 2)
    ]

    # The order's money and the buyer's statement agree with the invoice.
    money = ok(await client.get(f"{SO}/{so['id']}/money", headers=h))
    assert money["advance_totals"][0]["remaining"] == "0.0000"
    assert money["receivable"] == [
        {
            "currency": "USD",
            "outstanding": "4395.0000",
            "advances_remaining": "0.0000",
            "net": "4395.0000",
        }
    ]
    statement = ok(await client.get(f"{API}/parties/{cust}/statement", headers=h))
    balances = {c["currency"]: c["closing_balance"] for c in statement["currencies"]}
    assert balances == {"USD": "4395.0000"}

    # ------------------------------------------------------------ 6. supplier advance against the PO
    sup = await supplier(client, ws)
    po = await purchase_order(client, ws, sup, sales_order_id=so["id"])  # USD 9,500.00
    out = await outgoing(
        client,
        ws,
        sup,
        "2850.00",
        kind="advance",
        purchase_order_id=po["id"],
        bank_reference="UTR-SYN-77",
    )
    recorded = ok(
        await client.post(
            f"{OUTGOING}/{out['id']}/transitions",
            json={"to": "recorded"},
            headers=if_match(h, out["version"]),
        )
    )
    assert (recorded["status"], recorded["purchase_order_ref"]) == ("recorded", po["ref"])
    paid = ok(await client.get(OUTGOING, params={"purchase_order_id": po["id"]}, headers=h))
    assert sum(D(p["amount"]) for p in paid["items"] if p["status"] == "recorded") == D("2850")

    # ------------------------------------------------------------ 7. the owner dashboard
    dash = ok(await client.get(DASHBOARD, params={"period": "year"}, headers=h))
    assert (dash["base_currency"], dash["cash"]["date_from"]) == ("INR", "2026-04-01")
    assert dash["missing_rates"] == []
    # Received this financial year: the advance and the EUR receipt, at today's rates.
    assert amounts(dash["cash"]["received"]) == [("EUR", "4000.0000"), ("USD", "3735.0000")]
    assert dash["cash"]["received"]["base"] == str(
        (D("4000") * D("90") + D("3735") * D("84")).quantize(D("0.0001"))
    )
    # Expected: the invoice falls due on 10 December.
    assert amounts(dash["cash"]["expected_next_30_days"]) == [("USD", "4395.0000")]
    assert dash["cash"]["expected_next_30_days"]["base"] == "369180.0000"
    assert dash["cash"]["advances_held"]["amounts"] == []
    assert dash["cash"]["unmatched_receipts"]["amounts"] == []
    book = dash["order_book"]
    assert (book["open_orders"], amounts(book["balance"])) == (1, [("USD", "0.0000")])
    assert amounts(book["invoiced"]) == [("USD", "12450.0000")]
    assert dash["overdue"]["count"] == 0
    ageing = ok(await client.get(AGEING, headers=h))
    assert (
        ageing["totals"][0]["total"]
        == dash["cash"]["expected_next_30_days"]["amounts"][0]["amount"]
    )
    assert dash["proceeds"]["applies"] is True
    assert dash["proceeds"]["passed"] == 0
    assert all(a["severity"] != "critical" for a in dash["alerts"])
    ops_summary = ok(await client.get(f"{API}/operations/summary", headers=h))
    assert dash["approvals"]["count"] == ops_summary["decisions"]["count"]
    assert ok(await client.get(ADVANCES, params={"status": "held"}, headers=h))["items"] == []
