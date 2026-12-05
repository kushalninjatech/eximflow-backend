"""The "gated world" for the e-invoice send/share gate tests (#496, ADR 0453): an IN workspace
whose default entity is in scope of IRN since 2026-01-01, with a live LUT, a DE buyer, a confirmed
sales order, a shipment, a commercial invoice issued on that shipment (its snapshot requires the
IRN, none recorded) and a commercial invoice PDF uploaded on the shipment. All data is synthetic.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.masters.support import default_entity
from tests.integration.messages.support import Buyer, buyer, thread
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    API,
    INVOICES,
    customer,
    if_match,
    invoice,
    ok,
    sales_order,
    shipment,
)
from tests.synthetic_documents import pdf

CODE = "e_invoice_reference_missing"
IRN = "c0ffee00" * 8  # 64 hex characters, as the IRP returns (#498 may add the pattern)
OTHER_IRN = "deadbeef" * 8
MESSAGES = f"{API}/messages"
SHARE_LINKS = f"{API}/share-links"


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    """Fake storage, queue, scanner and PDF renderer, as in the messages tests (import this
    fixture into a test module that uploads documents)."""
    storage = FakeStorage()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: HtmlOnlyRenderer()
    return app


@dataclass(frozen=True)
class World:
    customer_id: str
    so: dict[str, Any]
    shipment: dict[str, Any]
    invoice: dict[str, Any]
    ci: dict[str, Any]
    recipient: Buyer


async def state_scope(
    client: httpx.AsyncClient, ws: Workspace, *, in_scope: bool = True, scheme: str = "IRN"
) -> None:
    entity = await default_entity(client, ws)
    ok(
        await client.put(
            f"{API}/entities/{entity['id']}/e-invoicing/{scheme}",
            json={
                "in_scope": in_scope,
                "since": "2026-01-01" if in_scope else None,
                "basis": "Synthetic turnover answer",
            },
            headers=ws.headers(),
        )
    )


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    code: str = "CI",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    return ok(
        await client.post(
            f"{API}/documents",
            files={
                "file": (
                    f"{code}.pdf",
                    pdf(((f"{code} {uuid.uuid4().hex[:6]}",),)),
                    "application/pdf",
                )
            },
            data={"document_type_code": code, "shipment_id": shipment_id},
            headers=headers or ws.headers(),
        ),
        201,
    )


async def gated_world(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    in_scope: bool = True,
    draft: bool = False,
    kind: str = "commercial",
    amount: str | None = None,
    scope: bool = True,
) -> World:
    """The gated world (module docstring); `in_scope=False`, `draft=True` or `kind="proforma"`
    build the same world that the gate lets through. `scope=False`: the workspace already
    stated its answer (a second world in the same workspace)."""
    if scope:
        # A stated answer either way: in scope since 2026-01-01, or not in scope.
        await state_scope(client, ws, in_scope=in_scope)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    shp = await shipment(client, ws, cust, so["id"])
    extra: dict[str, Any] = {"shipment_id": shp["id"]}
    if draft:
        extra["draft"] = True
    if kind != "commercial":
        extra["kind"] = kind
        extra["amount"] = amount or "1000.00"
    elif amount is not None:
        extra["amount"] = amount
    inv = await invoice(client, ws, so["id"], **extra)
    ci = await upload(client, ws, shp["id"], "CI")
    return World(cust, so, shp, inv, ci, await buyer(client, ws))


async def snapshot_e_invoice(ws: Workspace, invoice_id: str) -> Any:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = (
            await s.execute(
                text("SELECT tax_treatment FROM invoices WHERE id = :id"),
                {"id": uuid.UUID(invoice_id)},
            )
        ).one()
    snap = row[0]
    return None if snap is None else snap.get("e_invoice")


async def record_irn(
    client: httpx.AsyncClient,
    ws: Workspace,
    invoice_id: str,
    *,
    reference: str = IRN,
    version: int | None = None,
) -> httpx.Response:
    if version is None:
        version = ok(await client.get(f"{INVOICES}/{invoice_id}", headers=ws.headers()))["version"]
    return await client.put(
        f"{INVOICES}/{invoice_id}/e-invoice",
        json={"scheme": "IRN", "reference": reference},
        headers=if_match(ws.headers(), version),
    )


def message(w: World, document_ids: list[str], **kw: Any) -> dict[str, Any]:
    return {
        "subject_type": "shipment",
        "subject_id": w.shipment["id"],
        "channel": "email",
        "party_id": w.recipient.party,
        "contact_ids": [w.recipient.email_contact],
        "subject": f"Invoice for {w.shipment['ref']}",
        "body": "Dear Anna, please find our invoice. Regards",
        "document_ids": document_ids,
        "confirm_first_contact": True,
        **kw,
    }


async def open_whatsapp_window(client: httpx.AsyncClient, ws: Workspace, b: Buyer) -> None:
    contacts = ok(await client.get(f"{API}/parties/{b.party}/contacts", headers=ws.headers()))
    number = next(c["whatsapp"] for c in contacts if c["id"] == b.whatsapp_contact)  # type: ignore[union-attr,index]
    await thread(ws, party_id=b.party, channel="whatsapp", from_address=number, text="Send it")


def whatsapp(w: World, document_ids: list[str]) -> dict[str, Any]:
    data = message(w, document_ids, channel="whatsapp", contact_ids=[w.recipient.whatsapp_contact])
    data.pop("subject")
    return data


def refusal(r: httpx.Response) -> dict[str, Any]:
    """The 409 `e_invoice_reference_missing` details."""
    assert r.status_code == 409, r.text
    body: dict[str, Any] = r.json()
    details: dict[str, Any] = body["details"]
    assert details["code"] == CODE, body
    assert body["detail"]
    return details


def assert_refusal(r: httpx.Response, w: World, document_ids: list[str]) -> dict[str, Any]:
    details = refusal(r)
    assert details["scheme"] == "IRN"
    assert details["label"]
    assert details["invoices"] == [
        {
            "invoice_id": w.invoice["id"],
            "ref": w.invoice["ref"],
            "scheme": "IRN",
            "label": details["label"],
        }
    ]
    assert details["document_ids"] == sorted(document_ids)
    detail: str = r.json()["detail"]
    assert w.invoice["ref"] in detail
    assert details["label"] in detail
    return details


async def count(ws: Workspace, sql: str, **params: Any) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(sql), params)).scalar_one())


async def footprint(ws: Workspace) -> dict[str, int]:
    """Rows a send or share writes: approvals, outbox items, outbound messages, share links,
    audit rows and message/approval/share-link events."""
    return {
        "approvals": await count(ws, "SELECT count(*) FROM approvals"),
        "outbox": await count(ws, "SELECT count(*) FROM outbox"),
        "outbound_messages": await count(ws, "SELECT count(*) FROM outbound_messages"),
        "share_links": await count(ws, "SELECT count(*) FROM share_links"),
        "audit": await count(ws, "SELECT count(*) FROM audit_log"),
        "events": await count(
            ws,
            "SELECT count(*) FROM domain_events WHERE type LIKE 'message.%'"
            " OR type LIKE 'approval.%' OR type LIKE 'share_link.%'",
        ),
    }
