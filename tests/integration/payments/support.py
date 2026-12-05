"""Builders for the payments API tests: synthetic customers with contacts, priced and confirmed
sales orders, shipments, invoices and payments. All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
from sqlalchemy import delete, select

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.company import CompanyRegistration
from app.repositories.entity import LegalEntityRepository
from tests.integration.conftest import Workspace

API = "/api/v1"
INVOICES = f"{API}/invoices"
PAYMENTS = f"{API}/payments"
REALISATION = f"{API}/realisations"
INCENTIVES = f"{API}/incentives"
FX = f"{API}/fx-rates"
SO = f"{API}/orders/sales-orders"
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def post(
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    code: int = 201,
) -> dict[str, Any]:
    return ok(await client.post(url, json=body, headers=headers), code)


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    roles: list[str],
    *,
    country: str = "DE",
    contact: bool = True,
    terms: int | None = 30,
) -> str:
    tag = uuid.uuid4().hex[:6]
    body: dict[str, Any] = {
        "legal_name": f"{name} {tag}",
        "roles": roles,
        "country": country,
    }
    if terms is not None:
        body["payment_terms_days"] = terms
    party_id = str((await post(client, f"{API}/parties", body, ws.headers()))["id"])
    if contact:
        await post(
            client,
            f"{API}/parties/{party_id}/contacts",
            {"name": "Anna Synthetic", "email": f"anna-{tag}@example.test", "is_primary": True},
            ws.headers(),
        )
    return party_id


async def customer(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> str:
    return await party(client, ws, "Rhein Chemie Synthetic GmbH", ["customer"], **kw)


async def product(client: httpx.AsyncClient, ws: Workspace) -> str:
    tag = uuid.uuid4().hex[:6]
    body = {
        "sku": f"ACE-{tag}",
        "name": "Acetone (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
    }
    return str((await post(client, f"{API}/products", body, ws.headers()))["id"])


async def sales_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    *,
    qty: str = "1000",
    price: str = "12.4500",
    currency: str = "USD",
    status: str = "confirmed",
    export_control_cleared: bool = False,
    **kw: Any,
) -> dict[str, Any]:
    """A priced FOB sales order, with its PI issued and (by default) confirmed by the buyer.
    `export_control_cleared` (#497) classifies the product EAR99 and decides the line (catch-all
    all "no") before confirming, for a seller whose pack declares the EAR (a US workspace)."""
    product_id = await product(client, ws)
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "currency": currency,
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
        "lines": [
            {
                "product_id": product_id,
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": qty,
                "unit": "KGM",
                "unit_price": price,
            }
        ],
        **kw,
    }
    so = await post(client, SO, body, ws.headers())
    if status == "draft":
        return so
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    if status == "pi_issued":
        return so
    # --- #497 a US seller's pack declares the EAR: classify and decide before confirming
    if export_control_cleared:
        await post(
            client,
            f"{API}/products/{product_id}/export-controls",
            {"regime": "EAR", "code": None, "not_listed": True, "method": "self"},
            ws.headers(),
        )
        catch_all = {"military_end_use": False, "wmd_concern": False, "sanctioned_end_user": False}
        for line in so["lines"]:
            r = await client.put(
                f"{SO}/{so['id']}/lines/{line['id']}/export-control/EAR",
                json={"licence_required": False, "catch_all": catch_all},
                headers=ws.headers(),
            )
            assert r.status_code == 200, r.text
    # --- end #497
    return await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )


async def shipment(
    client: httpx.AsyncClient, ws: Workspace, customer_id: str, so_id: str | None, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "destination_country": "DE",
        "incoterm": "FOB",
        "payment_method": "open_account",
        "sales_order_id": so_id,
        **kw,
    }
    return await post(client, f"{API}/shipments", body, ws.headers())


# An Indian seller issues a commercial invoice under its pack's default treatment, export under
# LUT, only while it holds a live LUT (#60). The helpers that issue invoices file one first.
PREMISE_LUT = "AD2703260000001"  # synthetic ARN; no test files this number itself


async def live_lut(ws: Workspace) -> uuid.UUID | None:
    """File a live LUT (no start, valid to 2099) on the default entity of an Indian workspace
    unless that entity already holds a LUT. It goes straight into the table, so it schedules no
    reminder, writes no audit or event and isn't printed on documents. The id when one was filed
    here; None for another country or when a LUT is already on file."""
    context = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(context, ws.sessions) as s:
        entity = await LegalEntityRepository(s).default()
        if entity.country.strip().upper() != "IN":
            return None
        held = select(CompanyRegistration.id).where(
            CompanyRegistration.entity_id == entity.id,
            CompanyRegistration.type_code == "LUT",
            CompanyRegistration.archived_at.is_(None),
        )
        if (await s.execute(held.limit(1))).first() is not None:
            return None
        lut = CompanyRegistration(
            tenant_id=ws.tenant_id,
            entity_id=entity.id,
            country="IN",
            type_code="LUT",
            number=PREMISE_LUT,
            valid_to=date(2099, 3, 31),
            print_on_documents=False,
        )
        s.add(lut)
        await s.flush()
        return lut.id


@asynccontextmanager
async def lut_while_issuing(ws: Workspace) -> AsyncIterator[None]:
    """A live LUT only for the block, for a test that files its own LUT afterwards."""
    filed = await live_lut(ws)
    try:
        yield
    finally:
        if filed is not None:
            context = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
            async with tenant_session(context, ws.sessions) as s:
                await s.execute(delete(CompanyRegistration).where(CompanyRegistration.id == filed))


async def invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    so_id: str,
    headers: dict[str, str] | None = None,
    *,
    lut: bool = True,
    **kw: Any,
) -> dict[str, Any]:
    """POST /invoices (issued unless `draft=True`). With `lut` (the default) an Indian seller
    holds a live LUT first, also for a draft the test may finalise itself."""
    if lut:
        await live_lut(ws)
    return await post(client, INVOICES, {"sales_order_id": so_id, **kw}, headers or ws.headers())


async def payment(
    client: httpx.AsyncClient,
    ws: Workspace,
    amount: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"amount": amount, "currency": "USD", "value_date": "2026-12-01", **kw}
    return await post(client, PAYMENTS, body, headers or ws.headers())


@dataclass(frozen=True)
class Receivable:
    customer_id: str
    so: dict[str, Any]
    invoice: dict[str, Any]


async def receivable(
    client: httpx.AsyncClient, ws: Workspace, *, price: str = "12.4500", **kw: Any
) -> Receivable:
    """One customer, one confirmed order (USD 12,450.00 by default), one commercial invoice."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price=price)
    inv = await invoice(client, ws, so["id"], **kw)
    return Receivable(cust, so, inv)
