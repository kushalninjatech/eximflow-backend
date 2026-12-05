"""Builders for the report tests: synthetic masters, orders, shipments, invoices and declarations
created through the API, and a helper that runs a report. All data is synthetic."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import Workspace
from tests.integration.payments.support import live_lut

API = "/api/v1"
REPORTS = f"{API}/reports"
SO = f"{API}/orders/sales-orders"
SHIP = f"{API}/shipments"
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


@contextmanager
def counting(engine: AsyncEngine) -> Iterator[list[str]]:
    """Every SQL statement the engine runs inside the block."""
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, f"{r.request.method} {r.request.url}: {r.status_code} {r.text}"
    data: dict[str, Any] = r.json()
    return data


async def report(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    key: str,
    *,
    filters: dict[str, Any] | None = None,
    group_by: str | None = None,
    sort: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    status: int = 200,
) -> dict[str, Any]:
    params: dict[str, str] = {}
    if filters is not None:
        params["filters"] = json.dumps(filters)
    for name, value in (("group_by", group_by), ("sort", sort), ("cursor", cursor)):
        if value is not None:
            params[name] = value
    if limit is not None:
        params["limit"] = str(limit)
    return await ok(await client.get(f"{REPORTS}/{key}", params=params, headers=headers), status)


async def every_row(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, **kw: Any
) -> list[dict[str, Any]]:
    """Walk every page with the given page size; returns all rows in order."""
    out: list[dict[str, Any]] = []
    cursor = None
    while True:
        data = await report(client, headers, key, cursor=cursor, **kw)
        out += data["rows"]
        cursor = data["next_cursor"]
        if cursor is None:
            return out


def values(data: dict[str, Any], column: str) -> list[Any]:
    return [r["values"][column] for r in data["rows"]]


def total(block: dict[str, Any], column: str) -> list[tuple[str | None, str | None]]:
    """[(currency or unit, amount)] of a totals or group block."""
    return [(a.get("currency") or a.get("unit"), a["amount"]) for a in block["values"][column]]


async def party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    roles: list[str],
    *,
    country: str = "DE",
    headers: dict[str, str] | None = None,
) -> str:
    body = {"legal_name": f"{name} {uuid.uuid4().hex[:6]}", "roles": roles, "country": country}
    data = await ok(
        await client.post(f"{API}/parties", json=body, headers=headers or ws.headers()), 201
    )
    return str(data["id"])


async def product(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str = "Acetone (synthetic)",
    hs: str = "29141100",
) -> str:
    body = {
        "sku": f"SYN-{uuid.uuid4().hex[:6]}",
        "name": name,
        "category": "chemicals",
        "unit": "KGM",
        "hs_code": hs,
    }
    return str(
        (await ok(await client.post(f"{API}/products", json=body, headers=ws.headers()), 201))["id"]
    )


def so_line(
    product_id: str,
    qty: str,
    price: str,
    *,
    unit: str = "KGM",
    cost: str | None = None,
    supplier_id: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "product_id": product_id,
        "description": "Synthetic chemical, 200 kg drums",
        "quantity": qty,
        "unit": unit,
        "unit_price": price,
    }
    if cost is not None:
        body["unit_cost"] = cost
    if supplier_id is not None:
        body["supplier_id"] = supplier_id
    return body


async def order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    lines: list[dict[str, Any]],
    *,
    currency: str = "USD",
    ship_by: str | None = None,
    confirm: bool = True,
) -> dict[str, Any]:
    """A priced FOB sales order; by default the PI is issued and the buyer confirmed."""
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "currency": currency,
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
        "lines": lines,
    }
    if ship_by is not None:
        body["latest_ship_date"] = ship_by
    h = ws.headers()
    so = await ok(await client.post(SO, json=body, headers=h), 201)
    if not confirm:
        return so
    so = await ok(await client.post(f"{SO}/{so['id']}/issue-proforma", json={}, headers=h))
    return await ok(
        await client.post(f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=h)
    )


async def shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    *,
    so_id: str | None = None,
    **kw: Any,
) -> str:
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "FOB",
        "payment_method": "open_account",
        "sales_order_id": so_id,
        **kw,
    }
    return str((await ok(await client.post(SHIP, json=body, headers=ws.headers()), 201))["id"])


async def cargo(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    so_line_id: str | None,
    qty: str,
    unit: str = "KGM",
    hs: str | None = None,
) -> None:
    body: dict[str, Any] = {
        "description": "Synthetic chemical, 200 kg drums",
        "quantity": qty,
        "quantity_unit": unit,
        "sales_order_line_id": so_line_id,
    }
    if hs is not None:
        body["hs_code"] = hs
    await ok(await client.post(f"{SHIP}/{shipment_id}/lines", json=body, headers=ws.headers()), 201)


async def milestone(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, code: str, days_ago: int
) -> None:
    at = (NOW - timedelta(days=days_ago)).isoformat()
    await ok(
        await client.post(
            f"{SHIP}/{shipment_id}/milestones",
            json={"code": code, "actual_at": at},
            headers=ws.headers(),
        )
    )


async def sail(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> None:
    """Customs paperwork waived, declaration filed, cleared and sailed (ops `sailed`)."""
    h = ws.headers()
    reqs = await ok(await client.get(f"{SHIP}/{shipment_id}/requirements", headers=h))
    for code in reqs["outstanding_for_customs"]:
        await ok(
            await client.post(
                f"{SHIP}/{shipment_id}/requirements/{code}/waive",
                json={"reason": "Synthetic test: handled outside EximFlow"},
                headers=h,
            )
        )
    before = await ok(await client.get(f"{SHIP}/{shipment_id}", headers=h))
    if before["tracks"]["regulatory"]["state"] == "not_started":
        r = await client.post(
            f"{SHIP}/{shipment_id}/transitions",
            json={"track": "regulatory", "to": "filed"},
            headers=h,
        )
        assert r.status_code == 200, r.text
    await milestone(client, ws, shipment_id, "CUSTOMS_CLEARED", 12)
    await milestone(client, ws, shipment_id, "SAILED", 10)
    state = await ok(await client.get(f"{SHIP}/{shipment_id}", headers=h))
    assert state["tracks"]["ops"]["state"] == "sailed", state["tracks"]


async def fx(
    client: httpx.AsyncClient, ws: Workspace, base: str, quote: str, rate: str, on: str
) -> None:
    await ok(
        await client.post(
            f"{API}/fx-rates",
            json={"base": base, "quote": quote, "rate_date": on, "rate": rate, "source": "bank"},
            headers=ws.headers(),
        ),
        201,
    )


async def invoice(
    client: httpx.AsyncClient, ws: Workspace, so_id: str, **kw: Any
) -> dict[str, Any]:
    if not kw.get("draft"):
        await live_lut(ws)  # issued on create: #60's finalise checks need a live LUT (IN)
    return await ok(
        await client.post(
            f"{API}/invoices", json={"sales_order_id": so_id, **kw}, headers=ws.headers()
        ),
        201,
    )


# ---------------------------------------------------------------- export jobs

EXPORTS = f"{API}/exports"


async def run_export(
    ws: Workspace,
    storage: Any,
    export_id: str,
    pdf: Any = None,
    *,
    max_rows: int = 5000,
) -> str:
    """What the Celery worker does for one export job."""
    from app.core.constants import ActorType
    from app.core.tenancy import TenantContext
    from app.repositories.export import export_scope
    from app.services.export_service import ExportJobs, ExportSettings

    settings = ExportSettings(
        max_rows=max_rows,
        ttl=timedelta(days=7),
        signed_url_ttl=timedelta(minutes=15),
        batch_size=100,
    )
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    return await ExportJobs(export_scope(ws.sessions), storage, settings, pdf).run(
        ctx, uuid.UUID(export_id)
    )


async def export_file(ws: Workspace, storage: Any, export_id: str, extension: str) -> bytes:
    from app.core.constants import ActorType
    from app.core.tenancy import TenantContext

    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    data: bytes = await storage.get(ctx, f"exports/{export_id}{extension}")
    return data


# ---------------------------------------------------------------- an order book


@dataclass(frozen=True)
class Book:
    alpha: str
    busan: str
    supplier: str
    so1: dict[str, Any]
    so2: dict[str, Any]


async def book_data(client: httpx.AsyncClient, ws: Workspace) -> Book:
    alpha = await party(client, ws, "Alpha Chemie Synthetic GmbH", ["customer"])
    busan = await party(client, ws, "Busan Synthetic Co", ["customer"], country="KR")
    supplier = await party(client, ws, "Gujarat Solvents Synthetic", ["supplier"], country="IN")
    acetone = await product(client, ws, "Acetone (synthetic)")
    toluene = await product(client, ws, "Toluene (synthetic)", hs="29023000")
    so1 = await order(
        client,
        ws,
        alpha,
        [
            so_line(acetone, "1000", "2.5000", cost="1.8000", supplier_id=supplier),
            so_line(toluene, "2", "1500.0000", unit="TNE"),
        ],
        ship_by="2026-11-20",
    )
    so2 = await order(
        client, ws, busan, [so_line(acetone, "500", "3.0000")], currency="EUR", ship_by="2026-12-31"
    )
    # A draft is not in the book.
    await order(client, ws, alpha, [so_line(acetone, "10", "1.0000")], confirm=False)
    # 400 KGM and 500 KGM of the TNE line sailed; 100 KGM more is on a shipment still planning.
    sailed = await shipment(client, ws, alpha, so_id=so1["id"])
    l1, l2 = (ln["id"] for ln in so1["lines"])
    await cargo(client, ws, sailed, l1, "400")
    await cargo(client, ws, sailed, l2, "500", unit="KGM")
    await sail(client, ws, sailed)
    planning = await shipment(client, ws, alpha, so_id=so1["id"])
    await cargo(client, ws, planning, l1, "100")
    return Book(alpha, busan, supplier, so1, so2)
