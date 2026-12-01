"""Acceptance: a new workspace starts with its open book, AI off (ADR 0112-0114; CORE_PRODUCT_
CHECKLIST §4.17, §6; SCREEN_INVENTORY IMX-02).

Over HTTP, every AI feature switched off: download each kind's template → fill it (headers as
the template has them, the example row removed) → import parties and products → price lists →
open orders → open shipments → open invoices → open realisation entries → open LCs, fixing a
few invalid rows in place on the way → the receivables ageing, the order book's balances, the
shipment board's phases, the realisation due list and the LC's utilisation show the imported
book → confirming every import again creates nothing, and no model was called.

All companies, numbers and amounts are synthetic.
"""

from __future__ import annotations

import io
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
from openpyxl import load_workbook

from app.core.integration_constants import ImportKind
from app.services.payments_support import add_months
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import URL, XLSX, confirm, fix, rows, summary
from tests.integration.imports.opening import (
    CUSTOMER,
    CUSTOMER_TAX,
    INVOICE_DAYS_AGO,
    SECOND_CUSTOMER,
    day,
    invoice_row,
    lc_row,
    one,
    order_rows,
    realisation_row,
    shipment_row,
    today,
)
from tests.integration.imports.test_acceptance_ai_off import ai_runs

K = ImportKind
KINDS = [
    K.PARTIES,
    K.PRODUCTS,
    K.PRICE_LISTS,
    K.OPEN_ORDERS,
    K.OPEN_SHIPMENTS,
    K.OPEN_INVOICES,
    K.OPEN_REALISATIONS,
    K.OPEN_LCS,
]


async def template(client: httpx.AsyncClient, ws: Workspace, kind: ImportKind) -> bytes:
    r = await client.get(f"{URL}/templates/{kind.value}", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == XLSX
    return r.content


def fill(workbook: bytes, records: list[dict[str, str]], fields: dict[str, str]) -> bytes:
    """The downloaded template with its example row replaced by `records` (keyed by field)."""
    wb = load_workbook(io.BytesIO(workbook))
    sheet = wb.worksheets[0]
    headers = [c.value for c in sheet[1]]
    sheet.delete_rows(2)
    for record in records:
        sheet.append([record.get(fields[str(h)], "") for h in headers])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def field_names(client: httpx.AsyncClient, ws: Workspace, kind: ImportKind) -> dict[str, str]:
    """Header -> field, from the template's JSON field list (the wizard's map step)."""
    spec = await one(client, ws.headers(), f"{URL}/templates/{kind.value}", format="json")
    return {f["header"]: f["field"] for f in spec["fields"]}


async def import_by_hand(
    client: httpx.AsyncClient,
    ws: Workspace,
    templates: dict[ImportKind, bytes],
    kind: ImportKind,
    records: list[dict[str, str]],
) -> dict[str, Any]:
    """Upload the filled template and map every column by hand (AI off): validated."""
    fields = await field_names(client, ws, kind)
    data = fill(templates[kind], records, fields)
    r = await client.post(
        URL,
        files={"file": (f"{kind.value}.xlsx", io.BytesIO(data), XLSX)},
        data={"kind": kind.value},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    created = r.json()
    mapping = {
        "columns": [
            {"column": p["column"], "field": fields[p["header"]]} for p in created["proposal"]
        ]
    }
    r = await client.post(
        f"{URL}/{created['id']}/confirm-mapping", json=mapping, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def fix_invalid(
    client: httpx.AsyncClient, ws: Workspace, import_id: str, fixes: dict[int, dict[str, str]]
) -> None:
    """A person opens the invalid rows and corrects them in place."""
    invalid = {r["row_number"]: r for r in await rows(client, ws.headers(), import_id, "invalid")}
    for number, values in fixes.items():
        r = await fix(client, ws.headers(), import_id, invalid[number], values)
        assert r.status_code == 200, r.text
    assert await rows(client, ws.headers(), import_id, "invalid") == []


async def test_a_new_workspace_starts_with_its_open_book_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    off = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=h)
    assert off.status_code == 200, off.text
    templates = {kind: await template(client, ws, kind) for kind in KINDS}
    done: dict[ImportKind, dict[str, Any]] = {}

    # ------------------------------------------------ masters (existing kinds)
    parties = await import_by_hand(
        client,
        ws,
        templates,
        K.PARTIES,
        [
            {"legal_name": CUSTOMER, "roles": "Customer", "country": "Germany",
             "tax_id": CUSTOMER_TAX, "email": "einkauf@rhein-gewuerz.example.com",
             "payment_terms_days": "60"},
            {"legal_name": SECOND_CUSTOMER, "roles": "Customer", "country": "AE",
             "email": "buying@gulf-foods.example.com"},
        ],
    )  # fmt: skip
    done[K.PARTIES] = await confirm(client, h, parties["id"])
    products = await import_by_hand(
        client,
        ws,
        templates,
        K.PRODUCTS,
        [
            {"sku": "CUM-01", "name": "Cumin seeds", "hs_code": "0909.31", "unit": "kg"},
            {"sku": "TUR-02", "name": "Turmeric fingers", "hs_code": "0910.30", "unit": "kg"},
        ],
    )
    done[K.PRODUCTS] = await confirm(client, h, products["id"])

    # ------------------------------------------------ price lists
    lists = await import_by_hand(
        client,
        ws,
        templates,
        K.PRICE_LISTS,
        [
            {"price_list_name": "Germany synthetic", "currency": "USD", "incoterm": "FOB",
             "buyer": CUSTOMER, "sku": "CUM-01", "unit": "kg", "unit_price": "2.45",
             "price_breaks": "1000=2.40"},
            {"price_list_name": "Germany synthetic", "sku": "TUR-2", "unit_price": "1.80"},
        ],
    )  # fmt: skip
    assert lists["summary"] == summary(invalid=2)
    await fix_invalid(client, ws, lists["id"], {3: {"sku": "TUR-02"}})
    done[K.PRICE_LISTS] = await confirm(client, h, lists["id"])
    assert done[K.PRICE_LISTS]["summary"] == summary(created=2)

    # ------------------------------------------------ open orders
    first, second = order_rows()
    orders = await import_by_hand(
        client, ws, templates, K.OPEN_ORDERS, [first, {**second, "quantity": "5,000"}]
    )
    assert orders["summary"] == summary(invalid=2)
    await fix_invalid(client, ws, orders["id"], {3: {"quantity": "5000"}})
    done[K.OPEN_ORDERS] = await confirm(client, h, orders["id"])
    assert done[K.OPEN_ORDERS]["summary"] == summary(created=2)
    order_id = (await rows(client, h, orders["id"]))[0]["entity_id"]

    # ------------------------------------------------ open shipments
    in_transit = shipment_row()
    at_origin = {
        **shipment_row("OB-EXP-202"),
        "etd": "12/28/2027",
        "eta": "",
        "container_numbers": "",
        "bl_number": "",
        "ops_state": "Booked",
        "documents_state": "",
        "money_state": "",
        "regulatory_state": "",
        "quantity": "2000",
    }
    shipments = await import_by_hand(
        client, ws, templates, K.OPEN_SHIPMENTS, [in_transit, at_origin]
    )
    assert shipments["summary"] == summary(valid=1, invalid=1)
    await fix_invalid(client, ws, shipments["id"], {3: {"etd": day(5)}})
    done[K.OPEN_SHIPMENTS] = await confirm(client, h, shipments["id"])
    assert done[K.OPEN_SHIPMENTS]["summary"] == summary(created=2)

    # ------------------------------------------------ open invoices
    invoices = await import_by_hand(
        client,
        ws,
        templates,
        K.OPEN_INVOICES,
        [
            invoice_row(),
            invoice_row("OB-INV-303", buyer=SECOND_CUSTOMER, order_number="",
                        shipment_number="", currency="AED", invoice_date=day(-92),
                        due_date=day(-62), invoice_amount="18000", outstanding_amount="80000",
                        fx_rate="22.95"),
        ],
    )  # fmt: skip
    assert invoices["summary"] == summary(valid=1, invalid=1)
    await fix_invalid(client, ws, invoices["id"], {3: {"outstanding_amount": "8000"}})
    done[K.OPEN_INVOICES] = await confirm(client, h, invoices["id"])
    assert done[K.OPEN_INVOICES]["summary"] == summary(created=2)

    # ------------------------------------------------ open realisation entries
    realised = await import_by_hand(
        client,
        ws,
        templates,
        K.OPEN_REALISATIONS,
        [realisation_row(realisation_stage="FIRA received")],
    )
    assert realised["summary"] == summary(invalid=1)
    await fix_invalid(client, ws, realised["id"], {2: {"realisation_stage": "Bank advice"}})
    done[K.OPEN_REALISATIONS] = await confirm(client, h, realised["id"])
    assert done[K.OPEN_REALISATIONS]["summary"] == summary(created=1)

    # ------------------------------------------------ open LCs
    lcs = await import_by_hand(client, ws, templates, K.OPEN_LCS, [lc_row()])
    done[K.OPEN_LCS] = await confirm(client, h, lcs["id"])
    assert done[K.OPEN_LCS]["summary"] == summary(created=1)
    lc_id = (await rows(client, h, lcs["id"]))[0]["entity_id"]

    # ------------------------------------------------ the book reads right from day one
    ageing = await one(client, h, "/api/v1/payments/ageing")
    totals = {t["currency"]: Decimal(t["total"]) for t in ageing["totals"]}
    assert totals == {"USD": Decimal("5145.00"), "AED": Decimal("8000.00")}
    buckets = {
        (t["currency"], b["bucket"]): Decimal(b["amount"])
        for t in ageing["totals"]
        for b in t["buckets"]
        if b["amount"] and Decimal(b["amount"])
    }
    assert buckets == {("USD", "current"): Decimal("5145.00"), ("AED", "61_90"): Decimal("8000.00")}
    assert ageing["missing_rates"] == []
    assert Decimal(ageing["base"]["total"]) == Decimal("433466.25") + Decimal("183600.00")

    fulfilment = await one(client, h, f"/api/v1/orders/sales-orders/{order_id}/fulfilment")
    cumin, turmeric = fulfilment["lines"]
    # 4,000 kg shipped before + 3,000 kg at sea; 2,000 kg booked but not sailed.
    assert (Decimal(cumin["shipped"]), Decimal(cumin["allocated"]), Decimal(cumin["balance"])) == (
        Decimal(7000),
        Decimal(9000),
        Decimal(3000),
    )
    assert Decimal(turmeric["balance"]) == Decimal(5000)
    order = await one(client, h, f"/api/v1/orders/sales-orders/{order_id}")
    assert order["status"] == "partially_shipped"

    board = await one(client, h, "/api/v1/shipments", group_by="phase")
    phases = {g["key"]: g["count"] for g in board["groups"] if g["count"]}
    assert phases == {"in_transit": 1, "pre_shipment": 1}

    due = await one(client, h, "/api/v1/realisations", status="open")
    [entry] = due["items"]
    assert (entry["invoice_ref"], entry["current_stage"], entry["deadline"]) == (
        "OB-INV-301",
        "bank_advice",
        add_months(today() - timedelta(days=INVOICE_DAYS_AGO), 9).isoformat(),
    )
    assert entry["deadline_passed"] is False

    use = await one(client, h, f"/api/v1/letters-of-credit/{lc_id}/utilisation")
    assert (Decimal(use["drawn_amount"]), Decimal(use["balance"])) == (
        Decimal("7350.00"),
        Decimal("18375.00"),
    )

    # ------------------------------------------------ confirming again creates nothing
    shipments_before = len((await one(client, h, "/api/v1/shipments", limit=200))["items"])
    for kind, result in done.items():
        again = await confirm(client, h, result["id"])
        assert again["summary"] == result["summary"], kind
    assert len((await one(client, h, "/api/v1/shipments", limit=200))["items"]) == shipments_before
    assert len((await one(client, h, "/api/v1/invoices", limit=200))["items"]) == 2
    assert len((await one(client, h, "/api/v1/realisations"))["items"]) == 1
    assert len((await one(client, h, "/api/v1/letters-of-credit"))["items"]) == 1
    assert await ai_runs(ws) == 0
