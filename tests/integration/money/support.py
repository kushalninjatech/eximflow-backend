"""Builders for the money-gaps API tests (ADR 0121-0123): advances, payments out, FX rates,
purchase orders. All data is synthetic."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    API,
    FX,
    PAYMENTS,
    if_match,
    ok,
    party,
    product,
)

ADVANCES = f"{API}/advances"
OUTGOING = f"{API}/outgoing-payments"
DASHBOARD = f"{API}/dashboards/owner"
REALISED_FX = f"{PAYMENTS}/realised-fx"
PO = f"{API}/orders/purchase-orders"
SO = f"{API}/orders/sales-orders"


async def receipt_as_advance(
    client: httpx.AsyncClient,
    ws: Workspace,
    so_id: str,
    amount: str,
    *,
    currency: str = "USD",
    value_date: str = "2026-11-20",
    code: int = 201,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    """`POST /payments` holding the whole receipt as an advance for the order."""
    body = {
        "amount": amount,
        "currency": currency,
        "value_date": value_date,
        "sales_order_id": so_id,
        **kw,
    }
    return ok(await client.post(PAYMENTS, json=body, headers=headers or ws.headers()), code)


async def hold(
    client: httpx.AsyncClient,
    ws: Workspace,
    payment: dict[str, Any],
    so_id: str,
    amount: str,
    *,
    code: int = 200,
    version: int | None = None,
    **kw: Any,
) -> dict[str, Any]:
    headers = if_match(ws.headers(), version) if version is not None else ws.headers()
    r = await client.post(
        f"{PAYMENTS}/{payment['id']}/advances",
        json={"sales_order_id": so_id, "amount": amount, **kw},
        headers=headers,
    )
    return ok(r, code)


async def apply(
    client: httpx.AsyncClient,
    ws: Workspace,
    advance_id: str,
    lines: list[dict[str, Any]],
    *,
    code: int = 200,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    base = headers or ws.headers()
    r = await client.post(
        f"{ADVANCES}/{advance_id}/apply",
        json={"lines": lines},
        headers=if_match(base, version) if version is not None else base,
    )
    return ok(r, code)


async def advance(
    client: httpx.AsyncClient, ws: Workspace, advance_id: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    return ok(await client.get(f"{ADVANCES}/{advance_id}", headers=headers or ws.headers()))


async def fx_rate(
    client: httpx.AsyncClient,
    ws: Workspace,
    base: str,
    quote: str,
    rate: str,
    rate_date: str,
    source: str = "manual",
) -> dict[str, Any]:
    body = {"base": base, "quote": quote, "rate": rate, "rate_date": rate_date, "source": source}
    return ok(await client.post(FX, json=body, headers=ws.headers()), 201)


async def supplier(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> str:
    return await party(
        client, ws, "Gujarat Solvents Synthetic Pvt", ["supplier"], country="IN", **kw
    )


async def purchase_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    supplier_id: str,
    *,
    price: str = "9.5000",
    qty: str = "1000",
    currency: str = "USD",
    status: str = "issued",
    sales_order_id: str | None = None,
) -> dict[str, Any]:
    """A purchase order (USD 9,500.00 by default), issued unless asked otherwise."""
    product_id = await product(client, ws)
    body: dict[str, Any] = {
        "supplier_id": supplier_id,
        "currency": currency,
        "lines": [
            {
                "product_id": product_id,
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": qty,
                "unit": "KGM",
                "unit_price": price,
            }
        ],
    }
    if sales_order_id is not None:
        body["sales_order_id"] = sales_order_id
    po = ok(await client.post(PO, json=body, headers=ws.headers()), 201)
    if status == "draft":
        return po
    return ok(
        await client.post(
            f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
        )
    )


async def outgoing(
    client: httpx.AsyncClient,
    ws: Workspace,
    payee_id: str,
    amount: str,
    *,
    currency: str = "USD",
    code: int = 201,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "payee_party_id": payee_id,
        "amount": amount,
        "currency": currency,
        "payment_date": "2026-11-28",
        **kw,
    }
    r = await client.post(OUTGOING, json=body, headers=headers or ws.headers())
    return ok(r, code)


def tag() -> str:
    return uuid.uuid4().hex[:6].upper()
