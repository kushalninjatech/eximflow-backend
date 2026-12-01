"""Builders for the C1 sales API tests (ADRs 0086-0089), on top of the orders builders."""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    PO,
    QT,
    SO,
    Master,
    create_quotation,
    if_match,
    line,
    transition,
)

API = "/api/v1"
PIPELINE = f"{API}/orders/pipeline"
COSTING = f"{API}/costing/calculate"
LIMITS = f"{API}/settings/approval-limits"
FX = f"{API}/fx-rates"
GENERATE = f"{API}/documents/generate"
GENERATED = f"{API}/generated-documents"


async def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


async def set_limits(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    floor: str | None,
    role_limits: list[dict[str, str]] | None = None,
) -> None:
    current = await client.get(LIMITS, headers=ws.headers())
    etag = current.headers["ETag"]
    body: dict[str, Any] = {"margin_floor_pct": floor, "role_limits": role_limits or []}
    r = await client.put(LIMITS, json=body, headers={**ws.headers(), "If-Match": etag})
    assert r.status_code == 200, r.text


async def record_rate(
    client: httpx.AsyncClient, ws: Workspace, base: str, quote: str, rate: str, day: str
) -> None:
    body = {"base": base, "quote": quote, "rate": rate, "rate_date": day}
    await ok(await client.post(FX, json=body, headers=ws.headers()), 201)


async def thin_quotation(
    client: httpx.AsyncClient, ws: Workspace, m: Master, **kw: Any
) -> dict[str, Any]:
    """A draft quotation with a 2% margin (1.0000 against a cost of 0.9800)."""
    return await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "1000", "1.0000", unit_cost="0.9800", supplier_id=m.supplier)],
        **kw,
    )


async def confirmed_order(
    client: httpx.AsyncClient, ws: Workspace, m: Master, *, qty: str = "1000"
) -> dict[str, Any]:
    """Sent quotation → accepted (PI number issued) → confirmed sales order."""
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, qty, "1.2500", unit_cost="0.9800", supplier_id=m.supplier)],
    )
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept", json={"payment_method": "advance"}, headers=ws.headers()
        ),
        201,
    )
    so = accepted["sales_order"]
    return await ok(await transition(client, ws, f"{SO}/{so['id']}", "confirmed"))


__all__ = [
    "PO",
    "QT",
    "SO",
    "if_match",
]
