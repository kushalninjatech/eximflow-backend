"""Builders for the C5/C6 money tests (ADR 0102-0105): draft invoices, notes, IRMs, e-BRC files.
All data is synthetic."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.payments.support import API, INVOICES, PAYMENTS, if_match, live_lut, ok

IRMS = f"{API}/irms"
EBRCS = f"{API}/ebrcs"
AGEING = f"{PAYMENTS}/ageing"
REMINDERS = f"{API}/reminders"
PACKS = f"{API}/country-packs"


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def scalar(ws: Workspace, sql: str, **params: Any) -> Any:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).scalar_one()


async def rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def get(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> dict[str, Any]:
    return ok(await client.get(url, headers=headers))


async def finalize(
    client: httpx.AsyncClient,
    ws: Workspace,
    invoice: dict[str, Any],
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    await live_lut(ws)  # an Indian seller issues under a live LUT (#60)
    r = await client.post(
        f"{INVOICES}/{invoice['id']}/finalize",
        json=body or {},
        headers=if_match(headers or ws.headers(), invoice["version"]),
    )
    return ok(r)


async def note(
    client: httpx.AsyncClient,
    ws: Workspace,
    invoice_id: str,
    kind: str,
    amount: str,
    *,
    reason: str = "Synthetic adjustment",
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    r = await client.post(
        f"{INVOICES}/{invoice_id}/notes",
        json={"kind": kind, "amount": amount, "reason": reason, **kw},
        headers=ws.headers(),
    )
    return ok(r, code)


async def allocate(
    client: httpx.AsyncClient,
    ws: Workspace,
    payment_id: str,
    invoice_id: str,
    amount: str,
    *,
    charges: str = "0",
    **kw: Any,
) -> dict[str, Any]:
    line = {"invoice_id": invoice_id, "amount": amount, "bank_charges": charges, **kw}
    r = await client.post(
        f"{PAYMENTS}/{payment_id}/allocate", json={"lines": [line]}, headers=ws.headers()
    )
    return ok(r)


async def undo(
    client: httpx.AsyncClient,
    ws: Workspace,
    payment: dict[str, Any],
    allocation_id: str,
    *,
    reason: str | None = None,
    code: int = 200,
) -> dict[str, Any]:
    url = f"{PAYMENTS}/{payment['id']}/allocations/{allocation_id}"
    params = {"reason": reason} if reason else None
    r = await client.delete(url, params=params, headers=if_match(ws.headers(), payment["version"]))
    return ok(r, code)


async def irm(
    client: httpx.AsyncClient,
    ws: Workspace,
    amount: str,
    *,
    currency: str = "USD",
    reference: str | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    body = {
        "reference": reference or f"SYNIRM{uuid.uuid4().hex[:10].upper()}",
        "remittance_date": "2026-12-01",
        "currency": currency,
        "amount": amount,
        "purpose_code": "P0102",
        "bank_code": "SYNB0001234",
        "branch_code": "1234567",
        **kw,
    }
    return ok(await client.post(IRMS, json=body, headers=ws.headers()), code)


def ebrc_json(*records: dict[str, Any]) -> bytes:
    """The unencrypted DGFT `fetchEBRCDetails` shape (eBRC technical specification v1.3)."""
    return json.dumps(list(records)).encode()


def ebrc_record(
    number: str,
    value: str,
    *,
    sb: str | None = None,
    bill: str | None = None,
    currency: str = "USD",
    status: str = "F",
    realised: str = "01122026",
    issued: str = "01122026",
) -> dict[str, Any]:
    return {
        "eBRCNumber": number,
        "eBRCDate": issued,
        "eBRCStatus": status,
        "billNo": bill,
        "sbCumInvoiceNumber": sb,
        "sbCumInvoiceDate": None,
        "realisedValueFCC": value,
        "currencyCode": currency,
        "realizationDt": realised,
        "brcUtilStatus": "Available",
    }


async def import_ebrcs(
    client: httpx.AsyncClient,
    ws: Workspace,
    data: bytes,
    *,
    filename: str = "ebrc.json",
    headers: dict[str, str] | None = None,
    code: int = 201,
) -> dict[str, Any]:
    r = await client.post(
        f"{EBRCS}/import",
        files={"file": (filename, data, "application/octet-stream")},
        headers=headers or ws.headers(),
    )
    return ok(r, code)
