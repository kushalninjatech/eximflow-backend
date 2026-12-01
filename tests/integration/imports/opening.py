"""Shared steps for the open-balance import tests over HTTP (ADR 0112). Files use the template's
own headers, so every column maps without AI; values are synthetic."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

import httpx

from app.core import clock
from app.core.integration_constants import ImportKind
from app.services.imports.kinds import label, spec_for
from tests.integration.imports.helpers import URL, confirm, csv_bytes, rows, upload

Row = Mapping[str, object]

CUSTOMER = "Rhein Gewürz Synthetic GmbH"
CUSTOMER_TAX = "DE811111111"
SECOND_CUSTOMER = "Gulf Foods Synthetic LLC"


def today() -> date:
    """The workspace's day (test workspaces keep UTC)."""
    return clock.now().date()


def day(offset: int) -> str:
    """A date `offset` days from today, written day first as people do."""
    return f"{today() + timedelta(days=offset):%d/%m/%Y}"


INVOICE_DAYS_AGO = 10


def table(kind: ImportKind, *records: Row) -> bytes:
    """A CSV with the kind's template headers; each record names fields by their key."""
    fields = [f.field for f in spec_for(kind).fields]
    return csv_bytes(
        [
            [label(f) for f in fields],
            *([str(r.get(f.value, "") or "") for f in fields] for r in records),
        ]
    )


async def validate(
    client: httpx.AsyncClient, headers: dict[str, str], kind: ImportKind, *records: Row
) -> dict[str, Any]:
    """Upload and confirm the (fully deterministic) mapping: the import is validated."""
    created = await upload(
        client, headers, table(kind, *records), kind=kind.value, name=f"{kind.value}.csv"
    )
    mapping = {
        "columns": [
            {"column": p["column"], "field": p["field"]}
            for p in created["proposal"]
            if p["field"] and not p["ambiguous"]
        ]
    }
    r = await client.post(f"{URL}/{created['id']}/confirm-mapping", json=mapping, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def run(
    client: httpx.AsyncClient, headers: dict[str, str], kind: ImportKind, *records: Row
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate and confirm; returns the import and its rows."""
    validated = await validate(client, headers, kind, *records)
    done = await confirm(client, headers, validated["id"])
    return done, await rows(client, headers, validated["id"])


async def master_data(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, str]:
    """Two customers and three products, through the master-data imports."""
    parties = (
        {
            "legal_name": CUSTOMER,
            "roles": "Customer",
            "country": "Germany",
            "tax_id": CUSTOMER_TAX,
            "email": "einkauf@rhein-gewuerz.example.com",
            "payment_terms_days": "60",
        },
        {
            "legal_name": SECOND_CUSTOMER,
            "roles": "Customer",
            "country": "AE",
            "email": "buying@gulf-foods.example.com",
        },
    )
    done, _ = await run(client, headers, ImportKind.PARTIES, *parties)
    assert done["summary"]["created"] == 2, done
    products = (
        {"sku": "CUM-01", "name": "Cumin seeds", "hs_code": "0909.31", "unit": "kg"},
        {"sku": "TUR-02", "name": "Turmeric fingers", "hs_code": "0910.30", "unit": "kg"},
        {"sku": "VAL-03", "name": "Ball valve", "hs_code": "8481.80", "unit": "pcs"},
    )
    done, _ = await run(client, headers, ImportKind.PRODUCTS, *products)
    assert done["summary"]["created"] == 3, done
    r = await client.get("/api/v1/parties", params={"q": CUSTOMER}, headers=headers)
    return {"customer_id": r.json()["items"][0]["id"]}


def order_rows(number: str = "OB-SO-101") -> list[dict[str, str]]:
    return [
        {
            "order_number": number,
            "buyer": CUSTOMER,
            "customer_po_number": "RG-PO-5501",
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "CAD",
            "sku": "CUM-01",
            "quantity": "10000",
            "unit": "kg",
            "unit_price": "2.45",
            "shipped_quantity": "4000",
        },
        {"order_number": number, "sku": "TUR-02", "quantity": "5000", "unit_price": "1.80"},
    ]


def shipment_row(number: str = "OB-EXP-201", order: str = "OB-SO-101") -> dict[str, str]:
    return {
        "shipment_number": number,
        "trade_direction": "Export",
        "buyer": CUSTOMER,
        "order_number": order,
        "mode": "Sea",
        "pol": "INNSA",
        "pod": "DEHAM",
        "origin_country": "India",
        "destination_country": "Germany",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_method": "CAD",
        "etd": day(-12),
        "eta": day(16),
        "container_numbers": "MSCU1234566",
        "bl_number": "MEDUOB201",
        "ops_state": "Sailed",
        "documents_state": "In progress",
        "money_state": "Invoiced",
        "regulatory_state": "Post shipment",
        "sku": "CUM-01",
        "quantity": "3000",
        "unit": "kg",
    }


def invoice_row(number: str = "OB-INV-301", **changes: str) -> dict[str, str]:
    return {
        "invoice_number": number,
        "buyer": CUSTOMER,
        "order_number": "OB-SO-101",
        "shipment_number": "OB-EXP-201",
        "currency": "USD",
        "invoice_date": day(-INVOICE_DAYS_AGO),
        "due_date": day(50),
        "invoice_amount": "7350.00",
        "outstanding_amount": "5145.00",
        "fx_rate": "84.25",
        **changes,
    }


def realisation_row(**changes: str) -> dict[str, str]:
    return {
        "invoice_number": "OB-INV-301",
        "realised_amount": "2205.00",
        "realised_on": day(-7),
        "payment_reference": "SWIFT-OB-1",
        "realisation_stage": "Bank advice",
        "stage_reference": "FIRA-OB-1",
        "stage_date": day(-6),
        "declaration_number": "7712345",
        "declaration_date": day(-13),
        **changes,
    }


def lc_row(number: str = "OB-LC-401", **changes: str) -> dict[str, str]:
    return {
        "lc_number": number,
        "applicant": CUSTOMER,
        "issuing_bank": "Synthetic Handelsbank AG",
        "currency": "USD",
        "lc_amount": "24500.00",
        "tolerance_plus": "5",
        "tolerance_minus": "5",
        "issue_date": day(-60),
        "expiry_date": day(60),
        "latest_ship_date": day(30),
        "partial_shipments": "Allowed",
        "drawn_amount": "7350.00",
        "settled_amount": "0",
        "lc_status": "Accepted",
        "order_number": "OB-SO-101",
        **changes,
    }


async def one(client: httpx.AsyncClient, headers: dict[str, str], path: str, **params: Any) -> Any:
    r = await client.get(path, params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()
