"""Advances against orders over HTTP (ADR 0121): held from a receipt, answering a proforma, applied
to the order's invoices (partial, many-to-many, another currency), undone, released; the guards;
the order's money; ageing, summary and the buyer's statement; who sees what. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.money.support import (
    ADVANCES,
    SO,
    advance,
    apply,
    fx_rate,
    hold,
    receipt_as_advance,
)
from tests.integration.payments.money_support import AGEING, allocate, undo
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


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _order(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> tuple[str, dict[str, Any]]:
    cust = await customer(client, ws)
    return cust, await sales_order(client, ws, cust, **kw)


# ---------------------------------------------------------------- hold


async def test_a_receipt_recorded_for_an_order_is_held_as_its_advance(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust, so = await _order(client, ws)
    p = await receipt_as_advance(client, ws, so["id"], "3735.00", bank_reference="SYN-ADV-1")
    assert (p["status"], p["allocated_amount"], p["unallocated_amount"]) == (
        "allocated",
        "3735.0000",
        "0.0000",
    )
    assert p["payer_party_id"] == cust
    (adv,) = p["advances"]
    assert (adv["status"], adv["amount"], adv["remaining_amount"], adv["sales_order_ref"]) == (
        "held",
        "3735.0000",
        "3735.0000",
        so["ref"],
    )
    assert adv["received_on"] == "2026-11-20"
    listed = ok(
        await client.get(ADVANCES, params={"sales_order_id": so["id"]}, headers=ws.headers())
    )
    assert [a["id"] for a in listed["items"]] == [adv["id"]]
    # Never offered for matching: the money is assigned.
    sugg = ok(await client.get(f"{PAYMENTS}/{p['id']}/suggestions", headers=ws.headers()))
    assert sugg["suggestions"] == []


async def test_part_of_a_receipt_is_held_and_the_rest_stays_free(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust, so = await _order(client, ws)
    p = await payment(client, ws, "5000.00", payer_party_id=cust)
    held = await hold(client, ws, p, so["id"], "2000.00", version=p["version"])
    assert (held["status"], held["allocated_amount"], held["unallocated_amount"]) == (
        "partially_allocated",
        "2000.0000",
        "3000.0000",
    )
    # More than is left on the receipt.
    r = await hold(client, ws, held, so["id"], "3000.01", code=422)
    assert r["details"]["code"] == "advance_exceeds_payment"
    # A stale version.
    r = await hold(client, ws, held, so["id"], "1.00", code=412, version=p["version"])
    assert r["status"] == 412


@pytest.mark.parametrize(("amount", "code"), [("10.001", 422), ("0", 422), ("-5", 422)])
async def test_hold_refuses_amounts_that_cant_be_money(
    client: httpx.AsyncClient, ws: Workspace, amount: str, code: int
) -> None:
    _, so = await _order(client, ws)
    p = await payment(client, ws, "100.00")
    await hold(client, ws, p, so["id"], amount, code=code)


async def test_hold_needs_an_agreed_order_of_the_payer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust, draft = await _order(client, ws, status="draft")
    r = await receipt_as_advance(client, ws, draft["id"], "10.00", code=409)
    assert r["details"]["code"] == "advance_order_not_agreed"
    other_cust = await customer(client, ws)
    _, so = await _order(client, ws)
    r = await receipt_as_advance(client, ws, so["id"], "10.00", payer_party_id=other_cust, code=409)
    assert r["details"]["code"] == "advance_other_customer"
    r = await receipt_as_advance(
        client, ws, "00000000-0000-7000-8000-000000000000", "10.00", code=404
    )
    assert r["status"] == 404
    # Nothing was recorded by the refused calls.
    listed = ok(await client.get(PAYMENTS, headers=ws.headers()))
    assert listed["items"] == []
    assert cust


# ---------------------------------------------------------------- the proforma it answers


async def test_an_advance_answering_the_proforma_settles_it_and_release_reopens_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws, advance_pct="30")
    pi = await invoice(client, ws, so["id"], kind="proforma")
    assert pi["total_amount"] == "3735.0000"
    p = await receipt_as_advance(
        client, ws, so["id"], "3735.00", proforma_invoice_id=pi["id"], value_date="2026-11-25"
    )
    (adv,) = p["advances"]
    assert adv["proforma_ref"] == pi["ref"]
    settled = ok(await client.get(f"{INVOICES}/{pi['id']}", headers=ws.headers()))
    assert (settled["status"], settled["outstanding_amount"], settled["settled_on"]) == (
        "paid",
        "0.0000",
        "2026-11-25",
    )
    # Money answering a proforma is never matched to it directly.
    other = await payment(client, ws, "1.00")
    r = await client.post(
        f"{PAYMENTS}/{other['id']}/allocate",
        json={"lines": [{"invoice_id": pi["id"], "amount": "1.00"}]},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "proforma_takes_advance"
    # A paid proforma can't be cancelled while the advance stands.
    r = await client.post(
        f"{INVOICES}/{pi['id']}/transitions",
        json={"to": "cancelled", "reason": "Wrong"},
        headers=if_match(ws.headers(), settled["version"]),
    )
    assert r.status_code == 409
    released = ok(
        await client.post(
            f"{ADVANCES}/{adv['id']}/release",
            json={"reason": "Buyer asked to move it to another order"},
            headers=if_match(ws.headers(), adv["version"]),
        )
    )
    assert (released["status"], released["remaining_amount"], released["release_reason"]) == (
        "released",
        "0.0000",
        "Buyer asked to move it to another order",
    )
    reopened = ok(await client.get(f"{INVOICES}/{pi['id']}", headers=ws.headers()))
    assert (reopened["status"], reopened["outstanding_amount"], reopened["settled_on"]) == (
        "open",
        "3735.0000",
        None,
    )
    back = ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=ws.headers()))
    assert (back["status"], back["unallocated_amount"]) == ("unallocated", "3735.0000")
    # Released: kept, read-only.
    r = await client.post(
        f"{ADVANCES}/{adv['id']}/release",
        json={"reason": "Again"},
        headers=if_match(ws.headers(), released["version"]),
    )
    assert r.json()["details"]["code"] == "advance_released"


async def test_proforma_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, so = await _order(client, ws, advance_pct="30")
    pi = await invoice(client, ws, so["id"], kind="proforma")
    _, other_so = await _order(client, ws)
    r = await receipt_as_advance(
        client, ws, other_so["id"], "10.00", proforma_invoice_id=pi["id"], code=409
    )
    assert r["details"]["code"] == "advance_proforma_invalid"
    r = await receipt_as_advance(
        client, ws, so["id"], "10.00", currency="EUR", proforma_invoice_id=pi["id"], code=422
    )
    assert r["details"]["code"] == "advance_proforma_currency"
    r = await receipt_as_advance(
        client, ws, so["id"], "3735.01", proforma_invoice_id=pi["id"], code=422
    )
    assert r["details"]["code"] == "advance_proforma_exceeds"
    r = await client.post(
        PAYMENTS,
        json={
            "amount": "1",
            "currency": "USD",
            "value_date": "2026-12-01",
            "proforma_invoice_id": pi["id"],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- apply, undo, release


async def test_apply_partially_to_several_invoices_and_from_several_advances(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws)
    first = await invoice(client, ws, so["id"], amount="6000.00")
    second = await invoice(client, ws, so["id"], amount="6450.00")
    a1 = (await receipt_as_advance(client, ws, so["id"], "3000.00"))["advances"][0]
    a2 = (await receipt_as_advance(client, ws, so["id"], "1000.00"))["advances"][0]
    done = await apply(
        client,
        ws,
        a1["id"],
        [
            {"invoice_id": first["id"], "amount": "2000.00"},
            {"invoice_id": second["id"], "amount": "500.00"},
        ],
        version=a1["version"],
    )
    assert (done["advance"]["status"], done["advance"]["applied_amount"]) == (
        "partially_applied",
        "2500.0000",
    )
    assert [i["outstanding_amount"] for i in done["invoices"]] == ["4000.0000", "5950.0000"]
    assert all(line["advance_id"] == a1["id"] for line in done["advance"]["applications"])
    # The second advance settles the same invoice: many-to-many.
    done2 = await apply(client, ws, a2["id"], [{"invoice_id": first["id"], "amount": "1000.00"}])
    assert done2["advance"]["status"] == "applied"
    inv = ok(await client.get(f"{INVOICES}/{first['id']}", headers=ws.headers()))
    assert (inv["outstanding_amount"], inv["status"]) == ("3000.0000", "partially_paid")
    assert {a["advance_id"] for a in inv["allocations"]} == {a1["id"], a2["id"]}
    # Nothing more on the second one; more than what is left on the first.
    r = await apply(client, ws, a2["id"], [{"invoice_id": first["id"], "amount": "1"}], code=409)
    assert r["details"]["code"] == "advance_nothing_left"
    r = await apply(
        client, ws, a1["id"], [{"invoice_id": first["id"], "amount": "500.01"}], code=422
    )
    assert r["details"]["code"] == "advance_exceeds_left"
    # The receipt's own balance never moved: the advance had it.
    p = ok(await client.get(f"{PAYMENTS}/{a1['payment_id']}", headers=ws.headers()))
    assert (p["allocated_amount"], p["status"]) == ("3000.0000", "allocated")
    assert len(p["allocations"]) == 2


async def test_apply_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, so = await _order(client, ws, advance_pct="30")
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    pi = await invoice(client, ws, so["id"], kind="proforma")
    _, other_so = await _order(client, ws)
    other_inv = await invoice(client, ws, other_so["id"], amount="100.00")
    adv = (await receipt_as_advance(client, ws, so["id"], "5000.00"))["advances"][0]
    r = await apply(
        client, ws, adv["id"], [{"invoice_id": other_inv["id"], "amount": "1"}], code=409
    )
    assert r["details"]["code"] == "advance_other_order"
    r = await apply(client, ws, adv["id"], [{"invoice_id": pi["id"], "amount": "1"}], code=409)
    assert r["details"]["code"] == "advance_needs_commercial"
    r = await apply(
        client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "1000.01"}], code=422
    )
    assert r["details"]["code"] == "allocation_exceeds_invoice"
    r = await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "1.001"}], code=422)
    assert r["status"] == 422
    r = await apply(
        client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "1"}], version=99, code=412
    )
    assert r["status"] == 412
    missing = "00000000-0000-7000-8000-000000000000"
    await apply(client, ws, adv["id"], [{"invoice_id": missing, "amount": "1"}], code=404)
    await apply(client, ws, missing, [{"invoice_id": inv["id"], "amount": "1"}], code=404)
    # Nothing was applied by the refused calls.
    assert (await advance(client, ws, adv["id"]))["applied_amount"] == "0.0000"


async def test_an_advance_in_another_currency_applies_at_a_recorded_rate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws, currency="EUR")
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    adv = (await receipt_as_advance(client, ws, so["id"], "540.00", value_date="2026-11-20"))[
        "advances"
    ][0]
    r = await apply(
        client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "540.00"}], code=422
    )
    assert r["details"]["code"] == "allocation_needs_rate"
    await fx_rate(client, ws, "USD", "EUR", "0.92", "2026-11-19")
    done = await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "540.00"}])
    (line,) = done["advance"]["applications"]
    assert (
        line["currency"],
        line["invoice_currency"],
        line["invoice_amount"],
        line["fx_rate"],
    ) == (
        "USD",
        "EUR",
        "496.8000",
        "0.92000000",
    )
    assert done["invoices"][0]["outstanding_amount"] == "503.2000"


async def test_undo_an_application_from_the_advance_or_the_receipt(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws)
    inv = await invoice(client, ws, so["id"], amount="2000.00")
    p = await receipt_as_advance(client, ws, so["id"], "1500.00")
    adv = p["advances"][0]
    done = await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "1500.00"}])
    (app_line,) = done["advance"]["applications"]
    url = f"{ADVANCES}/{adv['id']}/applications/{app_line['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    r = await client.delete(url, headers=if_match(ws.headers(), adv["version"]))
    assert r.status_code == 412
    undone = ok(
        await client.delete(
            url,
            params={"reason": "Wrong invoice"},
            headers=if_match(ws.headers(), done["advance"]["version"]),
        )
    )
    assert (undone["status"], undone["applied_amount"], undone["applications"]) == (
        "held",
        "0.0000",
        [],
    )
    assert undone["reversed_applications"][0]["reversal_reason"] == "Wrong invoice"
    back = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert (back["status"], back["outstanding_amount"]) == ("open", "2000.0000")
    receipt = ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=ws.headers()))
    assert receipt["allocated_amount"] == "1500.0000"  # still held for the order
    # Applied again, then undone through the receipt's own route: the advance gets it back.
    again = await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "1000.00"}])
    receipt = ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=ws.headers()))
    live = next(a for a in receipt["allocations"] if a["advance_id"] == adv["id"])
    await undo(client, ws, receipt, live["id"])
    after = await advance(client, ws, adv["id"])
    assert (after["status"], after["applied_amount"]) == ("held", "0.0000")
    receipt = ok(await client.get(f"{PAYMENTS}/{p['id']}", headers=ws.headers()))
    assert (receipt["allocated_amount"], receipt["status"]) == ("1500.0000", "allocated")
    # Undone twice: 404 under the advance (it's reversed, not live) or 409 through the receipt.
    r = await client.delete(
        f"{ADVANCES}/{adv['id']}/applications/{live['id']}",
        headers=if_match(ws.headers(), after["version"]),
    )
    assert r.status_code == 409
    assert again


async def test_release_is_refused_while_anything_is_applied(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws)
    inv = await invoice(client, ws, so["id"], amount="100.00")
    adv = (await receipt_as_advance(client, ws, so["id"], "500.00"))["advances"][0]
    done = await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "100.00"}])
    r = await client.post(
        f"{ADVANCES}/{adv['id']}/release",
        json={"reason": "Refund"},
        headers=if_match(ws.headers(), done["advance"]["version"]),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "advance_applied"
    r = await client.post(f"{ADVANCES}/{adv['id']}/release", json={}, headers=ws.headers())
    assert r.status_code == 422  # a reason is required (before the precondition)


# ---------------------------------------------------------------- reads


async def test_the_orders_money_shows_advances_received_applied_and_remaining(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, so = await _order(client, ws, advance_pct="30")
    pi = await invoice(client, ws, so["id"], kind="proforma")
    await receipt_as_advance(client, ws, so["id"], "3735.00", proforma_invoice_id=pi["id"])
    inv = await invoice(client, ws, so["id"], amount="10000.00")
    adv = ok(await client.get(ADVANCES, params={"sales_order_id": so["id"]}, headers=ws.headers()))[
        "items"
    ][0]
    await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "3000.00"}])
    money = ok(await client.get(f"{SO}/{so['id']}/money", headers=ws.headers()))
    assert (
        money["order_total"],
        money["advance_requested"],
        money["invoiced"],
        money["to_invoice"],
    ) == (
        "12450.0000",
        "3735.0000",
        "10000.0000",
        "2450.0000",
    )
    assert [p["ref"] for p in money["proformas"]] == [pi["ref"]]
    assert [i["id"] for i in money["invoices"]] == [inv["id"]]
    assert money["advance_totals"] == [
        {
            "currency": "USD",
            "received": "3735.0000",
            "applied": "3000.0000",
            "remaining": "735.0000",
            "count": 1,
        }
    ]
    assert money["receivable"] == [
        {
            "currency": "USD",
            "outstanding": "7000.0000",
            "advances_remaining": "735.0000",
            "net": "6265.0000",
        }
    ]
    # Operations see the shape without amounts (ADR 0044).
    ops = await ws.add_member(Role.OPERATIONS)
    hidden = ok(await client.get(f"{SO}/{so['id']}/money", headers=ops))
    assert hidden["amounts_visible"] is False
    assert hidden["order_total"] is None
    assert hidden["advances"][0]["amount"] is None
    assert hidden["advance_totals"][0]["remaining"] is None
    assert (
        await client.get(f"{SO}/00000000-0000-7000-8000-000000000000/money", headers=ws.headers())
    ).status_code == 404


async def test_ageing_and_summary_show_advances_held_and_the_net(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust, so = await _order(client, ws)
    await invoice(client, ws, so["id"], amount="1000.00")
    await receipt_as_advance(client, ws, so["id"], "400.00")
    # A buyer with only an advance.
    lone, lone_so = await _order(client, ws)
    await receipt_as_advance(client, ws, lone_so["id"], "250.00")
    await fx_rate(client, ws, "USD", "INR", "84", "2026-11-30")
    report = ok(await client.get(AGEING, params={"group_by": "buyer"}, headers=ws.headers()))
    (usd,) = report["totals"]
    assert (usd["total"], usd["advances_held"], usd["net"]) == (
        "1000.0000",
        "650.0000",
        "350.0000",
    )
    assert (report["base"]["advances_held"], report["base"]["net"]) == ("54600.0000", "29400.0000")
    groups = {g["key"]: g for g in report["groups"]}
    assert groups[lone]["currencies"][0]["total"] == "0.0000"
    assert groups[lone]["currencies"][0]["net"] == "-250.0000"
    assert groups[cust]["currencies"][0]["net"] == "600.0000"
    summary = ok(await client.get(f"{PAYMENTS}/summary", headers=ws.headers()))
    assert summary["advances_held"] == [{"currency": "USD", "amount": "650.0000", "count": 2}]


async def test_the_statement_shows_advances_and_their_application(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust, so = await _order(client, ws)
    adv = (await receipt_as_advance(client, ws, so["id"], "3000.00", value_date="2026-11-01"))[
        "advances"
    ][0]
    inv = await invoice(client, ws, so["id"], amount="10000.00", issue_date="2026-11-10")
    await apply(client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "3000.00"}])
    p = await payment(client, ws, "3990.00", payer_party_id=cust, value_date="2026-11-25")
    await allocate(client, ws, p["id"], inv["id"], "3990.00", charges="10.00")
    await payment(client, ws, "15.00", payer_party_id=cust, value_date="2026-11-26")
    st = ok(await client.get(f"{API}/parties/{cust}/statement", headers=ws.headers()))
    (usd,) = st["currencies"]
    kinds = [
        (line["kind"], line["debit"], line["credit"], line["balance"]) for line in usd["lines"]
    ]
    assert kinds == [
        ("advance_received", "0.0000", "3000.0000", "-3000.0000"),
        ("invoice", "10000.0000", "0.0000", "7000.0000"),
        ("advance_applied", "3000.0000", "3000.0000", "7000.0000"),
        ("receipt", "0.0000", "3990.0000", "3010.0000"),
        ("bank_charges", "0.0000", "10.0000", "3000.0000"),
        ("unmatched_receipt", "0.0000", "15.0000", "2985.0000"),
    ]
    assert usd["closing_balance"] == "2985.0000"
    # The outstanding of the invoice agrees with the statement (less the unmatched money).
    assert (
        ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))["outstanding_amount"]
        == "3000.0000"
    )
    opened = ok(
        await client.get(
            f"{API}/parties/{cust}/statement",
            params={"date_from": "2026-11-20"},
            headers=ws.headers(),
        )
    )["currencies"][0]
    assert (opened["opening_balance"], len(opened["lines"])) == ("7000.0000", 3)
    r = await client.get(
        f"{API}/parties/{cust}/statement",
        params={"date_from": "2026-12-01", "date_to": "2026-11-01"},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(f"{API}/parties/{cust}/statement", headers=ops)).status_code == 403


async def test_who_may_hold_apply_and_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, so = await _order(client, ws)
    inv = await invoice(client, ws, so["id"], amount="100.00")
    adv = (await receipt_as_advance(client, ws, so["id"], "100.00"))["advances"][0]
    ops = await ws.add_member(Role.OPERATIONS)
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    for headers in (ops, viewer):
        r = await client.post(
            f"{ADVANCES}/{adv['id']}/apply",
            json={"lines": [{"invoice_id": inv["id"], "amount": "1"}]},
            headers=headers,
        )
        assert r.status_code == 403
        read = ok(await client.get(f"{ADVANCES}/{adv['id']}", headers=headers))
        assert (read["amount"], read["amounts_visible"]) == (None, False)
    done = await apply(
        client, ws, adv["id"], [{"invoice_id": inv["id"], "amount": "100.00"}], headers=finance
    )
    assert done["advance"]["status"] == "applied"
    hidden = ok(await client.get(f"{ADVANCES}/{adv['id']}", headers=viewer))
    assert hidden["applications"] == []


async def test_another_workspace_sees_none_of_it(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    _, so = await _order(client, ws)
    adv = (await receipt_as_advance(client, ws, so["id"], "100.00"))["advances"][0]
    oh = other_ws.headers()
    assert (await client.get(f"{ADVANCES}/{adv['id']}", headers=oh)).status_code == 404
    assert ok(await client.get(ADVANCES, headers=oh))["items"] == []
    r = await client.post(
        f"{ADVANCES}/{adv['id']}/release", json={"reason": "x"}, headers=if_match(oh, 1)
    )
    assert r.status_code == 404
    assert (await client.get(f"{SO}/{so['id']}/money", headers=oh)).status_code == 404
