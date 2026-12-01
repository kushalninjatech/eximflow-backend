"""Open-balance imports end to end (ADR 0112-0114), over HTTP on a real database: each kind
creates its records through its module, links resolve against earlier imports, the records are
marked as imported and audited, confirming again creates nothing, and the modules' balances
(fulfilment, tracks, ageing, realisation, utilisation) include the opening amounts.
Synthetic data only."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select

from app.core.constants import ActorType, NumberingReset, Role
from app.core.integration_constants import ImportKind
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.imports import ImportedRecord
from app.services.payments_support import add_months
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import URL, confirm, fix, rows, summary
from tests.integration.imports.opening import (
    CUSTOMER,
    INVOICE_DAYS_AGO,
    day,
    invoice_row,
    lc_row,
    master_data,
    one,
    order_rows,
    realisation_row,
    run,
    shipment_row,
    today,
    validate,
)

K = ImportKind


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def imported_records(ws: Workspace, import_id: str) -> list[ImportedRecord]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(ImportedRecord).where(ImportedRecord.import_id == import_id)
        return list((await s.execute(stmt)).scalars())


async def history(client: httpx.AsyncClient, ws: Workspace, subject: str, sid: str) -> list[Any]:
    page = await one(client, ws.headers(), "/api/v1/audit", subject_type=subject, subject_id=sid)
    return page["items"]  # type: ignore[no-any-return]


async def book(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """Masters, one open order and one in-flight shipment of it."""
    h = ws.headers()
    await master_data(client, h)
    orders, order_lines = await run(client, h, K.OPEN_ORDERS, *order_rows())
    assert orders["summary"] == summary(created=2), order_lines
    shipments, shipment_lines = await run(client, h, K.OPEN_SHIPMENTS, shipment_row())
    assert shipments["summary"] == summary(created=1), shipment_lines
    return {
        "order_id": order_lines[0]["entity_id"],
        "orders_import": orders["id"],
        "shipment_id": shipment_lines[0]["entity_id"],
        "shipments_import": shipments["id"],
    }


# ---------------------------------------------------------------- price lists


async def test_price_lists_are_created_activated_and_priced(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await master_data(client, h)
    lines = [
        {
            "price_list_name": "Germany 2026 synthetic",
            "currency": "USD",
            "incoterm": "FOB",
            "valid_from": "01/04/2026",
            "valid_to": "31/03/2027",
            "buyer": CUSTOMER,
            "sku": "CUM-01",
            "unit": "kg",
            "moq": "500",
            "unit_price": "2.45",
            "price_breaks": "1000=2.40; 5000=2.35",
        },
        {"price_list_name": "Germany 2026 synthetic", "sku": "TUR-02", "unit_price": "1.80"},
        {
            "price_list_name": "General synthetic",
            "currency": "EUR",
            "sku": "VAL-03",
            "unit_price": "11",
        },
    ]
    done, created = await run(client, h, K.PRICE_LISTS, *lines)
    assert done["summary"] == summary(created=3)
    assert created[0]["entity_id"] == created[1]["entity_id"] != created[2]["entity_id"]
    detail = await one(client, h, f"/api/v1/price-lists/{created[0]['entity_id']}")
    assert (detail["status"], detail["currency"], detail["line_count"]) == ("active", "USD", 2)
    assert [b["name"] for b in detail["buyers"]] == [CUSTOMER]
    buyer = detail["buyers"][0]["id"]
    product = detail["lines"][0]["product_id"]
    found = await one(
        client,
        h,
        "/api/v1/price-lists/lookup",
        product=product,
        buyer=buyer,
        qty="2000",
        date="2026-12-02",
    )
    assert found["found"] is True
    assert Decimal(found["match"]["unit_price"]) == Decimal("2.40")
    marked = await imported_records(ws, done["id"])
    assert {(m.subject_type, tuple(m.row_numbers)) for m in marked} == {
        ("price_list", (2, 3)),
        ("price_list", (4,)),
    }
    entries = await history(client, ws, "price_list", created[0]["entity_id"])
    assert any("Imported as an opening balance" in (e["summary"] or "") for e in entries)
    again = await confirm(client, h, done["id"])
    assert again["summary"] == done["summary"]
    # The same names in a new file are duplicates of the lists.
    dup, dup_rows = await run(client, h, K.PRICE_LISTS, *lines)
    assert dup["summary"] == summary(duplicate=3)
    assert dup_rows[0]["entity_id"] == created[0]["entity_id"]


# ---------------------------------------------------------------- orders and shipments


async def test_open_orders_and_shipments_feed_fulfilment_and_tracks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    ids = await book(client, ws)
    order = await one(client, h, f"/api/v1/orders/sales-orders/{ids['order_id']}")
    assert (order["ref"], order["status"], order["customer_po_number"]) == (
        "OB-SO-101",
        "partially_shipped",
        "RG-PO-5501",
    )
    assert [Decimal(ln["opening_shipped_qty"]) for ln in order["lines"]] == [Decimal(4000), 0]
    fulfilment = await one(client, h, f"/api/v1/orders/sales-orders/{ids['order_id']}/fulfilment")
    cumin, turmeric = fulfilment["lines"]
    # 4,000 shipped before the import + 3,000 on the imported shipment that sailed.
    assert Decimal(cumin["shipped"]) == Decimal(7000)
    assert Decimal(cumin["opening_shipped"]) == Decimal(4000)
    assert Decimal(cumin["balance"]) == Decimal(3000)
    assert Decimal(turmeric["balance"]) == Decimal(5000)

    shipment = await one(client, h, f"/api/v1/shipments/{ids['shipment_id']}")
    assert shipment["ref"] == "OB-EXP-201"
    assert shipment["phase"] == "in_transit"
    assert {t: v["state"] for t, v in shipment["tracks"].items()} == {
        "ops": "sailed",
        "documents": "in_progress",
        "money": "invoiced",
        "regulatory": "post_shipment",
    }
    changes = await one(client, h, f"/api/v1/shipments/{ids['shipment_id']}/track-changes")
    assert {c["source"] for c in changes["items"]} == {"opening_balance"}
    found = await one(client, h, "/api/v1/lookup", ref="MSCU1234566")
    assert [m["subject_id"] for m in found["matches"]] == [ids["shipment_id"]]
    found = await one(client, h, "/api/v1/lookup", ref="MEDUOB201")
    assert [m["subject_id"] for m in found["matches"]] == [ids["shipment_id"]]
    marked = await imported_records(ws, ids["shipments_import"])
    assert [(m.subject_type, m.row_numbers) for m in marked] == [("shipment", [2])]

    # Short-closing what is left never touches what shipped before.
    line_id = order["lines"][0]["id"]
    r = await client.post(
        f"/api/v1/orders/sales-orders/{ids['order_id']}/lines/{line_id}/cancel",
        json={"reason": "Buyer reduced the order"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    after = await one(client, h, f"/api/v1/orders/sales-orders/{ids['order_id']}/fulfilment")
    assert Decimal(after["lines"][0]["cancelled"]) == Decimal(3000)
    assert Decimal(after["lines"][0]["balance"]) == Decimal(0)

    # Confirming either import again creates nothing.
    for key in ("orders_import", "shipments_import"):
        again = await confirm(client, h, ids[key])
        assert again["summary"]["created"] in (1, 2)
    listed = await one(client, h, "/api/v1/shipments", q="OB-EXP-201")
    assert len(listed["items"]) == 1


async def test_a_bad_line_holds_back_its_order_until_fixed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await master_data(client, h)
    good, bad = order_rows("OB-SO-777")
    bad = {**bad, "sku": "NO-SUCH-SKU"}
    validated = await validate(client, h, K.OPEN_ORDERS, good, bad)
    assert validated["summary"] == summary(invalid=2)
    listed = await rows(client, h, validated["id"])
    assert [e["code"] for e in listed[0]["errors"]] == ["group_has_errors"]
    assert [(e["field"], e["code"]) for e in listed[1]["errors"]] == [("sku", "product_not_found")]
    done = await confirm(client, h, validated["id"])
    assert done["summary"]["created"] == 0
    r = await fix(client, h, validated["id"], listed[1], {"sku": "TUR-02"})
    assert r.status_code == 200, r.text
    refreshed = await rows(client, h, validated["id"])
    assert {row["status"] for row in refreshed} == {"valid"}
    # The held-back first row moved too, so its version moved.
    assert refreshed[0]["version"] > listed[0]["version"]
    done = await confirm(client, h, validated["id"])
    assert done["summary"] == summary(created=2)


async def test_kept_numbers_never_collide_with_the_series(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await master_data(client, h)
    r = await client.put(
        "/api/v1/numbering-series/sales_order",
        json={"template": "SO/{fy}/{seq:4}", "reset": NumberingReset.FISCAL_YEAR.value},
        headers=h,
    )
    assert r.status_code in (200, 201), r.text
    validated = await validate(client, h, K.OPEN_ORDERS, *order_rows("SO/26-27/0042"))
    listed = await rows(client, h, validated["id"])
    assert ("order_number", "number_in_series") in [
        (e["field"], e["code"]) for e in listed[0]["errors"]
    ]


# ---------------------------------------------------------------- invoices, realisation, LCs


async def test_open_invoices_realisations_and_lcs(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    ids = await book(client, ws)
    invoices, invoice_rows = await run(
        client,
        h,
        K.OPEN_INVOICES,
        invoice_row(),
        invoice_row("OB-INV-302", order_number="", shipment_number="", invoice_amount="1000",
                    outstanding_amount="1000", invoice_date=day(-92), due_date=day(-62),
                    fx_rate=""),
    )  # fmt: skip
    assert invoices["summary"] == summary(created=2), invoice_rows
    invoice = await one(client, h, f"/api/v1/invoices/{invoice_rows[0]['entity_id']}")
    assert (invoice["ref"], invoice["status"]) == ("OB-INV-301", "partially_paid")
    assert Decimal(invoice["outstanding_amount"]) == Decimal("5145.00")
    assert Decimal(invoice["settled_amount"]) == Decimal("2205.00")
    rates = await one(client, h, "/api/v1/fx-rates", base="USD", quote="INR")
    assert [Decimal(r["rate"]) for r in rates["items"]] == [Decimal("84.25")]
    ageing = await one(client, h, "/api/v1/payments/ageing")
    [usd] = ageing["totals"]
    assert (usd["currency"], Decimal(usd["total"]), usd["count"]) == ("USD", Decimal("6145.00"), 2)
    # Today's rate came with the file, so the base-currency column is complete from day one.
    assert ageing["missing_rates"] == []
    assert Decimal(ageing["base"]["total"]) == Decimal("517716.25")

    realised, realised_rows = await run(client, h, K.OPEN_REALISATIONS, realisation_row())
    assert realised["summary"] == summary(created=1), realised_rows
    entries = await one(client, h, "/api/v1/realisations", status="open")
    [entry] = entries["items"]
    assert entry["payment_id"] is None
    assert (entry["current_stage"], entry["declaration_ref"]) == ("bank_advice", "7712345")
    # IN: 9 months from the invoice date for foreign-currency exports (ADR 0105).
    assert (
        entry["deadline"] == add_months(today() - timedelta(days=INVOICE_DAYS_AGO), 9).isoformat()
    )
    assert [s["done"] for s in entry["stages"]] == [True, True, False, False]
    shipment = await one(client, h, f"/api/v1/shipments/{ids['shipment_id']}")
    assert shipment["tracks"]["money"]["state"] == "partly_paid"
    # More than was paid before the import is refused.
    more, more_rows = await run(client, h, K.OPEN_REALISATIONS, realisation_row(
        payment_reference="SWIFT-OB-2", realised_amount="10"))  # fmt: skip
    assert more["summary"] == summary(invalid=1)
    assert more_rows[0]["errors"][0]["code"] == "invoice_not_settled"

    lcs, lc_rows = await run(client, h, K.OPEN_LCS, lc_row())
    assert lcs["summary"] == summary(created=1), lc_rows
    lc_id = lc_rows[0]["entity_id"]
    lc = await one(client, h, f"/api/v1/letters-of-credit/{lc_id}")
    assert lc["status"] == "accepted"
    assert Decimal(lc["utilised_amount"]) == Decimal("7350.00")
    use = await one(client, h, f"/api/v1/letters-of-credit/{lc_id}/utilisation")
    assert Decimal(use["drawn_amount"]) == Decimal("7350.00")
    assert Decimal(use["opening_drawn_amount"]) == Decimal("7350.00")
    assert Decimal(use["balance"]) == Decimal("18375.00")
    assert [link["subject_id"] for link in use["links"]] == [ids["order_id"]]

    for done in (invoices, realised, lcs):
        again = await confirm(client, h, done["id"])
        assert again["summary"] == done["summary"]
    assert len((await one(client, h, "/api/v1/realisations"))["items"]) == 1


async def test_an_invoice_the_order_cannot_take_is_not_created(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await book(client, ws)
    done, listed = await run(
        client, h, K.OPEN_INVOICES, invoice_row(invoice_amount="99999", outstanding_amount="1")
    )
    assert done["summary"] == summary(invalid=1)
    assert listed[0]["errors"][0]["code"] == "not_created"
    assert "order total" in listed[0]["errors"][0]["message"]


# ---------------------------------------------------------------- permissions and isolation


async def test_each_kind_needs_its_own_permission(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    sales = await ws.add_member(Role.SALES)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(f"{URL}/templates/open_orders", headers=finance)
    assert r.status_code == 403
    r = await client.get(f"{URL}/templates/open_invoices", headers=finance)
    assert r.status_code == 200
    r = await client.get(f"{URL}/templates/open_invoices", headers=sales)
    assert r.status_code == 403
    r = await client.get(f"{URL}/templates/price_lists", headers=viewer)
    assert r.status_code == 403
    await master_data(client, ws.headers())
    orders = await validate(client, sales, K.OPEN_ORDERS, *order_rows())
    # Finance can't read, fix or confirm a trade import, and doesn't see it listed.
    assert (await client.get(f"{URL}/{orders['id']}", headers=finance)).status_code == 403
    assert (await client.post(f"{URL}/{orders['id']}/confirm", headers=finance)).status_code == 403
    listed = await one(client, finance, URL)
    assert orders["id"] not in [i["id"] for i in listed["items"]]
    owner_list = await one(client, ws.headers(), URL)
    assert orders["id"] in [i["id"] for i in owner_list["items"]]


async def test_references_never_cross_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ids = await book(client, ws)
    other = other_ws.headers()
    assert (await client.get(f"{URL}/{ids['orders_import']}", headers=other)).status_code == 404
    await master_data(client, other)
    # The other workspace's order number doesn't resolve here.
    validated = await validate(client, other, K.OPEN_SHIPMENTS, shipment_row("OB-EXP-999"))
    listed = await rows(client, other, validated["id"])
    assert ("order_number", "order_not_found") in [
        (e["field"], e["code"]) for e in listed[0]["errors"]
    ]
    assert await imported_records(other_ws, ids["orders_import"]) == []
