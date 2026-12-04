"""Accounting sync against Postgres (ADR 0395): domain events reconcile records into sync items
in their own transaction, documents are built from the current records and mapping, and one
ledger is active at a time. The provider is the in-memory fake's shape; nothing is sent here (the
dispatcher is the next ticket). All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.accounting.base import (
    AccountingContact,
    AccountingCreditNote,
    AccountingDocument,
    AccountingInvoice,
    AccountingPayment,
    AccountingVoid,
    ExternalKind,
    ExternalRef,
)
from app.core import clock
from app.core.accounting_constants import AccountingProviderKey, AccountKey
from app.core.constants import ActorType
from app.core.exceptions import ConflictError
from app.core.integration_constants import ImportKind
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.accounting import AccountingConnection, AccountingMapping, AccountingSyncItem
from app.repositories.accounting import AccountingRepositories
from app.repositories.activity import AuditRepository, EventRepository
from app.services.accounting.engine import AccountingConnections, AccountingSyncEngine, SendOutcome
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import day, invoice_row, run
from tests.integration.payments.money_support import allocate, get, note, undo
from tests.integration.payments.support import (
    API,
    FX,
    INVOICES,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
)
from tests.integration.tally.support import set_mapping

XERO = AccountingProviderKey.XERO
USD_RATE = {
    "base": "USD",
    "quote": "INR",
    "rate_date": "2026-11-19",
    "rate": "84.25",
    "source": "reference",
}
CREDENTIALS = '{"access_token": "synthetic-access", "refresh_token": "synthetic-refresh"}'


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def in_tx[T](ws: Workspace, fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return await fn(s)


def _engine(ws: Workspace, s: AsyncSession) -> AccountingSyncEngine:
    return AccountingSyncEngine(ctx(ws), AccountingRepositories.on(s))


def _connections(ws: Workspace, s: AsyncSession) -> AccountingConnections:
    return AccountingConnections(
        ctx(ws), AccountingRepositories.on(s), AuditRepository(s), EventRepository(s)
    )


async def connect(ws: Workspace, provider: AccountingProviderKey = XERO) -> AccountingConnection:
    async def go(s: AsyncSession) -> AccountingConnection:
        return await _connections(ws, s).connect(
            provider,
            credentials_ref=CREDENTIALS,
            external_org_id="org-synthetic",
            external_org_name="Synthetic Books Ltd",
        )

    return await in_tx(ws, go)


async def map_all(ws: Workspace, *, tax_keys: tuple[str, ...] = ("default",)) -> None:
    """Every account, the tax treatments given, the default bank account and the sales item."""

    async def go(s: AsyncSession) -> None:
        rows = [("account", k.value, f"acc-{k.value}") for k in AccountKey]
        rows += [("tax", key, "tax-zero") for key in tax_keys]
        rows += [("bank_account", "default", "bank-default"), ("item", "sales", "item-sales")]
        for kind, key, external in rows:
            s.add(
                AccountingMapping(
                    tenant_id=ws.tenant_id,
                    provider=XERO.value,
                    kind=kind,
                    local_key=key,
                    external_id=external,
                    external_name=external.title(),
                )
            )

    await in_tx(ws, go)


async def unmap(ws: Workspace, kind: str, key: str) -> None:
    async def go(s: AsyncSession) -> None:
        await s.execute(
            delete(AccountingMapping).where(
                AccountingMapping.kind == kind, AccountingMapping.local_key == key
            )
        )

    await in_tx(ws, go)


async def items(ws: Workspace) -> list[AccountingSyncItem]:
    async def go(s: AsyncSession) -> list[AccountingSyncItem]:
        stmt = select(AccountingSyncItem).order_by(
            AccountingSyncItem.created_at, AccountingSyncItem.id
        )
        rows = list((await s.execute(stmt)).scalars())
        s.expunge_all()
        return rows

    return await in_tx(ws, go)


def shape(rows: list[AccountingSyncItem]) -> list[tuple[str, str, str]]:
    return [(r.record_type, r.action, r.status) for r in rows]


def of(
    rows: list[AccountingSyncItem], record_type: str, action: str = "create"
) -> AccountingSyncItem:
    [found] = [r for r in rows if r.record_type == record_type and r.action == action]
    return found


async def prepare(ws: Workspace, item_id: uuid.UUID) -> tuple[AccountingDocument | None, Any]:
    """The dispatcher's build step; (document, the item after it)."""

    async def go(s: AsyncSession) -> tuple[AccountingDocument | None, Any]:
        engine = _engine(ws, s)
        item = await AccountingRepositories.on(s).items.get_one(item_id, lock=True)
        if item is None:
            return None, None
        doc = await engine.prepare(item)
        if await AccountingRepositories.on(s).items.get_one(item_id) is None:
            return doc, None  # dropped
        return doc, (item.status, item.error_code, item.error_message)

    return await in_tx(ws, go)


async def send(ws: Workspace, item_id: uuid.UUID, kind: str, external_id: str) -> None:
    """The provider accepted the item (what the dispatcher records)."""

    async def go(s: AsyncSession) -> None:
        engine = _engine(ws, s)
        item = await AccountingRepositories.on(s).items.get_one(item_id, lock=True)
        assert item is not None
        await engine.mark_sending(item)
        await engine.apply_result(
            item, SendOutcome.done(ExternalRef(kind, external_id)), now=clock.now()
        )

    await in_tx(ws, go)


async def usd_invoice(
    client: httpx.AsyncClient, ws: Workspace, *, issue_date: str = "2026-11-20", **kw: Any
) -> tuple[str, dict[str, Any]]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], issue_date=issue_date, **kw)
    return cust, inv


async def cancel_invoice(
    client: httpx.AsyncClient, ws: Workspace, invoice_id: str, reason: str
) -> None:
    current = await get(client, f"{INVOICES}/{invoice_id}", ws.headers())
    r = await client.post(
        f"{INVOICES}/{invoice_id}/transitions",
        json={"to": "cancelled", "reason": reason},
        headers=if_match(ws.headers(), current["version"]),
    )
    assert ok(r)["status"] == "cancelled"


async def tax_key(ws: Workspace, invoice_id: str) -> str:
    async def go(s: AsyncSession) -> str:
        code = (
            await s.execute(
                text("SELECT tax_treatment_code FROM invoices WHERE id = :id"), {"id": invoice_id}
            )
        ).scalar_one()
        return str(code) if code else "default"

    return await in_tx(ws, go)


# ================================================================ AC1


async def test_ac1_issue_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    cust, inv = await usd_invoice(client, ws)

    rows = await items(ws)
    assert shape(rows) == [("contact", "create", "pending"), ("invoice", "create", "pending")]
    contact, created = rows
    assert contact.record_id == uuid.UUID(cust)
    assert created.record_id == uuid.UUID(inv["id"])
    assert created.provider == "xero"
    assert created.idempotency_key == f"xero:invoice:{inv['id']}:create:{inv['version']}"
    assert created.record_version == inv["version"]

    # Reconciling again, directly and through later events that move the invoice's version (a
    # payment), creates no second invoice item.
    async def again(s: AsyncSession) -> None:
        engine = _engine(ws, s)
        for _ in range(2):
            assert (await engine.reconcile_invoice(uuid.UUID(inv["id"]))) is not None
            await engine.reconcile("invoice", uuid.UUID(inv["id"]))

    await in_tx(ws, again)
    pay = await payment(client, ws, "1000.00")
    await allocate(client, ws, pay["id"], inv["id"], "1000.00")
    assert (await get(client, f"{INVOICES}/{inv['id']}", ws.headers()))["version"] > inv["version"]
    await in_tx(ws, again)
    rows = await items(ws)
    assert [r.record_type for r in rows].count("invoice") == 1
    assert [r.record_type for r in rows].count("contact") == 1
    assert of(rows, "invoice").idempotency_key == created.idempotency_key
    # The receipt is its own item.
    assert of(rows, "payment").status == "pending"


async def test_nothing_is_queued_without_books(client: httpx.AsyncClient, ws: Workspace) -> None:
    await usd_invoice(client, ws)
    assert await items(ws) == []
    # Invoices finalised before the books were connected are presumed to be in them already.
    _, before = await usd_invoice(client, ws)
    await connect(ws)

    async def go(s: AsyncSession) -> None:
        assert await _engine(ws, s).reconcile_invoice(uuid.UUID(before["id"])) is None

    await in_tx(ws, go)
    assert await items(ws) == []
    # Disconnected books get nothing either.
    await in_tx(ws, lambda s: _connections(ws, s).disconnect(XERO))
    await usd_invoice(client, ws)
    assert await items(ws) == []


# ================================================================ AC2


async def test_ac2_void_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    await map_all(ws)

    # Sent, then cancelled: a void follows it.
    _, sent = await usd_invoice(client, ws, amount="1000.00")
    rows = await items(ws)
    await send(ws, of(rows, "contact").id, ExternalKind.CONTACT, "xero-contact-1")
    await send(ws, of(rows, "invoice").id, ExternalKind.INVOICE, "xero-inv-1")
    await cancel_invoice(client, ws, sent["id"], "Wrong buyer")
    rows = await items(ws)
    void = of(rows, "invoice", "void")
    assert (void.status, void.record_id) == ("pending", uuid.UUID(sent["id"]))
    version = (await get(client, f"{INVOICES}/{sent['id']}", ws.headers()))["version"]
    assert void.idempotency_key == f"xero:invoice:{sent['id']}:void:{version}"
    assert of(rows, "invoice").status == "done"
    doc, _ = await prepare(ws, void.id)
    assert doc == AccountingVoid(
        ref=ExternalRef(ExternalKind.INVOICE, "xero-inv-1"),
        reason="Cancelled in EximFlow: Wrong buyer",
        idempotency_key=void.idempotency_key,
    )
    # Reconciling the cancellation again adds no second void.

    async def again(s: AsyncSession) -> None:
        await _engine(ws, s).reconcile_invoice(uuid.UUID(sent["id"]))

    await in_tx(ws, again)
    assert len([r for r in await items(ws) if r.action == "void"]) == 1

    # Never sent, then cancelled: the pending create is dropped, nothing is voided.
    _, unsent = await usd_invoice(client, ws, amount="500.00")
    assert any(r.record_id == uuid.UUID(unsent["id"]) for r in await items(ws))
    await cancel_invoice(client, ws, unsent["id"], "Duplicate")
    assert not any(r.record_id == uuid.UUID(unsent["id"]) for r in await items(ws))


async def test_a_void_waits_for_a_create_in_flight(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    _, inv = await usd_invoice(client, ws, amount="800.00")
    created = of(await items(ws), "invoice")

    async def sending(s: AsyncSession) -> None:
        item = await AccountingRepositories.on(s).items.get_one(created.id, lock=True)
        assert item is not None
        await _engine(ws, s).mark_sending(item)

    await in_tx(ws, sending)
    await cancel_invoice(client, ws, inv["id"], "Raised in error")
    void = of(await items(ws), "invoice", "void")
    doc, after = await prepare(ws, void.id)
    assert doc is None
    assert after == ("pending", "waiting_for", f"Waits for Invoice {inv['ref']} to reach Xero.")
    # The create turned out refused: there is nothing to void, so the void is dropped.

    async def refused(s: AsyncSession) -> None:
        item = await AccountingRepositories.on(s).items.get_one(created.id, lock=True)
        assert item is not None
        item.status = "failed"

    await in_tx(ws, refused)
    doc, after = await prepare(ws, void.id)
    assert (doc, after) == (None, None)
    assert [r.action for r in await items(ws) if r.record_id == uuid.UUID(inv["id"])] == ["create"]


# ================================================================ AC3


async def _imported_invoice(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    cust = await customer(client, ws)
    buyer = ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))["legal_name"]
    done, rows = await run(
        client,
        ws.headers(),
        ImportKind.OPEN_INVOICES,
        invoice_row(
            "OLD-INV-0001",
            buyer=str(buyer),
            order_number="",
            shipment_number="",
            invoice_date=day(-50),
            due_date=day(10),
            invoice_amount="1500.00",
            outstanding_amount="1500.00",
        ),
    )
    assert done["summary"]["created"] == 1, rows
    return cust, str(rows[0]["entity_id"])


async def test_ac3_imported_never_synced(client: httpx.AsyncClient, ws: Workspace) -> None:
    await connect(ws)
    await map_all(ws)
    cust, imported = await _imported_invoice(client, ws)
    assert await items(ws) == []

    # Receipts, notes and reconciles against the opening balance never queue anything.
    pay = await payment(client, ws, "600.00")
    allocated = await allocate(client, ws, pay["id"], imported, "600.00")
    await note(client, ws, imported, "credit", "100.00")

    async def again(s: AsyncSession) -> None:
        engine = _engine(ws, s)
        assert await engine.reconcile_invoice(uuid.UUID(imported)) is None
        allocation_id = allocated["payment"]["allocations"][0]["id"]
        assert await engine.reconcile_allocation(uuid.UUID(allocation_id)) is None
        await engine.reconcile("payment", uuid.UUID(pay["id"]))

    await in_tx(ws, again)
    assert await items(ws) == []

    # The same customer's next invoice, made in EximFlow, is pushed as usual.
    so = await sales_order(client, ws, cust)
    fresh = await invoice(client, ws, so["id"], amount="200.00")
    rows = await items(ws)
    assert shape(rows) == [("contact", "create", "pending"), ("invoice", "create", "pending")]
    assert of(rows, "invoice").record_id == uuid.UUID(fresh["id"])


# ================================================================ AC4


async def test_ac4_build_and_missing_mapping(client: httpx.AsyncClient, ws: Workspace) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    cust, inv = await usd_invoice(client, ws)
    await map_all(ws, tax_keys=(await tax_key(ws, inv["id"]),))
    party = ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))
    rows = await items(ws)
    contact_item, invoice_item = of(rows, "contact"), of(rows, "invoice")

    # The invoice waits for its customer to reach the books first.
    doc, after = await prepare(ws, invoice_item.id)
    assert doc is None
    assert after == (
        "pending",
        "waiting_for",
        f"Waits for Customer {party['legal_name']} to reach Xero.",
    )
    contact, _ = await prepare(ws, contact_item.id)
    assert isinstance(contact, AccountingContact)
    assert (contact.name, contact.country, contact.existing) == (party["legal_name"], "DE", None)
    assert contact.email is not None
    assert contact.email.endswith("@example.test")
    await send(ws, contact_item.id, ExternalKind.CONTACT, "xero-contact-9")

    doc, _ = await prepare(ws, invoice_item.id)
    assert isinstance(doc, AccountingInvoice)
    assert doc.number == inv["ref"]
    assert doc.contact == ExternalRef(ExternalKind.CONTACT, "xero-contact-9")
    # Its own currency, at the rate EximFlow booked it at, never the provider's.
    assert (doc.currency, doc.base_currency, doc.exchange_rate) == ("USD", "INR", Decimal("84.25"))
    assert doc.total == Decimal(inv["total_amount"])
    [line] = doc.lines
    # A customer abroad (DE) from an Indian workspace: export sales.
    assert (line.account_ref, line.tax_ref, line.item_ref) == (
        "acc-export_sales",
        "tax-zero",
        "item-sales",
    )
    assert (line.quantity, line.unit, line.unit_price) == (Decimal(1), "EA", doc.total)
    assert doc.idempotency_key == invoice_item.idempotency_key

    # A missing mapping: the item waits, naming it.
    await unmap(ws, "account", "export_sales")
    so = await sales_order(client, ws, cust)
    second = await invoice(client, ws, so["id"], issue_date="2026-11-20", amount="300.00")
    item = next(r for r in await items(ws) if r.record_id == uuid.UUID(second["id"]))
    doc, after = await prepare(ws, item.id)
    assert doc is None
    assert after == (
        "waiting",
        "mapping_missing",
        "Map the 'Export sales' account to a Xero account.",
    )

    # Mapped again: waiting items go back to the queue and build.
    await map_one(ws, "account", "export_sales", "acc-export-2")

    async def requeue(s: AsyncSession) -> int:
        return await AccountingRepositories.on(s).items.requeue_waiting(
            "xero", ["mapping_missing"], clock.now()
        )

    assert await in_tx(ws, requeue) == 1
    doc, after = await prepare(ws, item.id)
    assert isinstance(doc, AccountingInvoice)
    assert doc.lines[0].account_ref == "acc-export-2"
    assert after[0] == "pending"


async def map_one(ws: Workspace, kind: str, key: str, external: str) -> None:
    async def go(s: AsyncSession) -> None:
        s.add(
            AccountingMapping(
                tenant_id=ws.tenant_id,
                provider="xero",
                kind=kind,
                local_key=key,
                external_id=external,
            )
        )

    await in_tx(ws, go)


async def test_a_foreign_invoice_without_eximflows_rate_waits(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await connect(ws)
    _, inv = await usd_invoice(client, ws, issue_date="2026-09-01")
    await map_all(ws, tax_keys=(await tax_key(ws, inv["id"]),))
    await send(ws, of(await items(ws), "contact").id, ExternalKind.CONTACT, "xero-contact-2")
    doc, after = await prepare(ws, of(await items(ws), "invoice").id)
    assert doc is None
    assert after[:2] == ("waiting", "rate_missing")
    assert after[2] == (
        f"Invoice {inv['ref']} is in USD but EximFlow has no USD to INR rate for 2026-09-01. "
        "Record the rate: Xero gets EximFlow's rate, never its own."
    )


# ================================================================ notes, receipts, contacts


async def test_notes_and_receipts_follow_their_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    _, inv = await usd_invoice(client, ws)
    await map_all(ws, tax_keys=(await tax_key(ws, inv["id"]),))
    rows = await items(ws)
    await send(ws, of(rows, "contact").id, ExternalKind.CONTACT, "xero-contact-3")
    await send(ws, of(rows, "invoice").id, ExternalKind.INVOICE, "xero-inv-3")

    cn = await note(client, ws, inv["id"], "credit", "450.00", reason="Short shipment")
    dn = await note(client, ws, inv["id"], "debit", "120.00", reason="Extra freight")
    pay = await payment(client, ws, "1000.00")
    allocated = await allocate(client, ws, pay["id"], inv["id"], "980.00", charges="20.00")
    rows = await items(ws)
    assert [r.record_type for r in rows] == [
        "contact",
        "invoice",
        "credit_note",
        "debit_note",
        "payment",
    ]

    credit, _ = await prepare(ws, of(rows, "credit_note").id)
    assert isinstance(credit, AccountingCreditNote)
    assert credit.applies_to == ExternalRef(ExternalKind.INVOICE, "xero-inv-3")
    assert (credit.number, credit.total, credit.exchange_rate) == (
        cn["ref"],
        Decimal("450.00"),
        Decimal("84.25"),
    )
    assert credit.lines[0].account_ref == "acc-credit_notes"
    assert credit.reason == "Short shipment"

    debit, _ = await prepare(ws, of(rows, "debit_note").id)
    assert isinstance(debit, AccountingInvoice)
    assert (debit.number, debit.total, debit.reference) == (
        dn["ref"],
        Decimal("120.00"),
        inv["ref"],
    )
    assert debit.lines[0].account_ref == "acc-debit_notes"

    receipt, _ = await prepare(ws, of(rows, "payment").id)
    assert isinstance(receipt, AccountingPayment)
    assert receipt.invoice == ExternalRef(ExternalKind.INVOICE, "xero-inv-3")
    assert (receipt.currency, receipt.bank_charges) == ("USD", Decimal("20.00"))
    assert receipt.amount == Decimal(allocated["payment"]["allocations"][0]["invoice_amount"])
    assert (receipt.deposit_account_ref, receipt.bank_charges_account_ref) == (
        "bank-default",
        "acc-bank_charges",
    )
    # Not converted by the bank: the rate recorded on or before the value date.
    assert receipt.exchange_rate == Decimal("84.25")

    # Undone before it was sent: the receipt is dropped. A sent credit note cancelled: voided.
    await undo(client, ws, allocated["payment"], allocated["payment"]["allocations"][0]["id"])
    await send(ws, of(rows, "credit_note").id, ExternalKind.CREDIT_NOTE, "xero-cn-1")
    r = await client.patch(
        f"{INVOICES}/{inv['id']}/notes/{cn['id']}",
        json={"status": "cancelled", "cancel_reason": "raised in error"},
        headers=if_match(ws.headers(), cn["version"]),
    )
    assert r.status_code == 200, r.text
    rows = await items(ws)
    assert "payment" not in [r.record_type for r in rows]
    void = of(rows, "credit_note", "void")
    doc, _ = await prepare(ws, void.id)
    assert doc == AccountingVoid(
        ref=ExternalRef(ExternalKind.CREDIT_NOTE, "xero-cn-1"),
        reason="Cancelled in EximFlow: raised in error",
        idempotency_key=void.idempotency_key,
    )


async def test_a_customer_change_after_sync_is_an_update(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    cust, _ = await usd_invoice(client, ws)
    contact = of(await items(ws), "contact")
    # A change while the contact is unsent needs no new item: it is built from the customer.
    party = ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))
    r = await client.patch(
        f"{API}/parties/{cust}",
        json={"display_name": "Rhein Synthetic"},
        headers=if_match(ws.headers(), party["version"]),
    )
    assert r.status_code == 200, r.text
    assert [r.record_type for r in await items(ws)].count("contact") == 1
    await send(ws, contact.id, ExternalKind.CONTACT, "xero-contact-4")

    party = ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))
    r = await client.patch(
        f"{API}/parties/{cust}",
        json={"display_name": "Rhein Synthetic Two"},
        headers=if_match(ws.headers(), party["version"]),
    )
    assert r.status_code == 200, r.text
    update = of(await items(ws), "contact", "update")
    assert update.record_version == r.json()["version"]
    doc, _ = await prepare(ws, update.id)
    assert isinstance(doc, AccountingContact)
    assert doc.existing == ExternalRef(ExternalKind.CONTACT, "xero-contact-4")
    assert doc.display_name == "Rhein Synthetic Two"


# ================================================================ AC5


async def test_ac5_one_active_ledger_db_index(client: httpx.AsyncClient, ws: Workspace) -> None:
    first = await connect(ws)
    assert (first.status, first.version) == ("connected", 1)
    with pytest.raises(ConflictError) as raised:
        await connect(ws, AccountingProviderKey.QUICKBOOKS)
    assert raised.value.details is not None
    assert raised.value.details["code"] == "accounting_already_connected"
    # Signing in to the same books again refreshes them and keeps when they were connected.
    again = await connect(ws)
    assert (again.id, again.version, again.connected_at) == (first.id, 2, first.connected_at)

    # The partial unique index holds even when the check is bypassed (two requests racing).
    async def race(s: AsyncSession) -> None:
        await AccountingRepositories.on(s).connections.add(
            AccountingConnection(
                tenant_id=ws.tenant_id,
                provider="zoho_books",
                status="connected",
                connected_at=clock.now(),
                version=1,
            )
        )

    with pytest.raises(ConflictError) as raised:
        await in_tx(ws, race)
    assert raised.value.details == {"code": "accounting_already_connected"}

    async def raw(s: AsyncSession) -> None:
        await s.execute(
            text(
                "INSERT INTO accounting_connections (id, tenant_id, provider, status, connected_at,"
                " version) VALUES (gen_random_uuid(), :t, 'quickbooks', 'needs_reconnect', now(), 1)"
            ),
            {"t": ws.tenant_id},
        )

    with pytest.raises(IntegrityError, match="uq_accounting_connections_active"):
        await in_tx(ws, raw)

    # Disconnected books free the workspace for others.
    await in_tx(ws, lambda s: _connections(ws, s).disconnect(XERO))
    other = await connect(ws, AccountingProviderKey.QUICKBOOKS)
    assert other.status == "connected"


async def test_ac5_tally_and_cloud_books_never_both(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await set_mapping(client, ws)  # Tally sync on
    with pytest.raises(ConflictError) as raised:
        await connect(ws)
    assert raised.value.details == {"code": "accounting_already_connected", "provider": "tally"}


async def test_credentials_are_encrypted_at_rest(ws: Workspace) -> None:
    conn = await connect(ws)

    async def raw(s: AsyncSession) -> str:
        value = (
            await s.execute(
                text("SELECT credentials_ref FROM accounting_connections WHERE id = :id"),
                {"id": conn.id},
            )
        ).scalar_one()
        return str(value)

    stored = await in_tx(ws, raw)
    assert stored.startswith("enc:v1:")
    assert "synthetic-access" not in stored

    async def read(s: AsyncSession) -> str | None:
        found = await AccountingRepositories.on(s).connections.active()
        return found.credentials_ref if found else None

    assert await in_tx(ws, read) == CREDENTIALS
    # Disconnecting forgets them.
    await in_tx(ws, lambda s: _connections(ws, s).disconnect(XERO))
    assert await in_tx(ws, raw) == "None"


async def test_another_workspace_sees_none_of_it(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect(ws)
    await map_all(ws)
    _, inv = await usd_invoice(client, ws)
    assert len(await items(ws)) == 2

    async def look(s: AsyncSession) -> tuple[int, int, int, object]:
        counts = []
        for table in ("accounting_connections", "accounting_mappings", "accounting_sync_items"):
            counts.append((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())
        engine = _engine(other_ws, s)
        return counts[0], counts[1], counts[2], await engine.reconcile_invoice(uuid.UUID(inv["id"]))

    assert await in_tx(other_ws, look) == (0, 0, 0, None)
    # The other workspace connecting the same provider is its own, unaffected.
    await connect(other_ws)
    assert await items(other_ws) == []
