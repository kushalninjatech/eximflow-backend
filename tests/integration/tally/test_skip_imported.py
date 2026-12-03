"""Records imported as opening balances are already in the customer's Tally books, so Tally sync
never posts them again (#24, ADR 0112 §7, ADR 0116). All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
import structlog
from structlog.testing import capture_logs

from app.core import copy
from app.core.integration_constants import ImportKind
from app.core.tally_constants import SyncKind
from app.db.session import tenant_session
from app.models.imports import ImportedRecord
from app.models.tally import TallySyncItem
from app.repositories.tally import TallyRepositories
from app.services.tally import engine as engine_module
from app.services.tally.engine import (
    IMPORTED_OPENING_BALANCE,
    INVOICE,
    ResolvedError,
    TallySyncEngine,
    sales_key,
)
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import day, invoice_row, run
from tests.integration.payments.support import API, customer, invoice, ok, sales_order
from tests.integration.tally.support import (
    ctx,
    execute,
    lease,
    ready,
    reconcile,
    sync_log,
)

OLD_REF = "OLD-INV-0001"


async def _with_engine[T](ws: Workspace, fn: Callable[[TallySyncEngine], Awaitable[T]]) -> T:
    """Run `fn` with the workspace's engine in one tenant transaction (the worker's shape)."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return await fn(TallySyncEngine(ctx(ws), TallyRepositories.on(s)))


async def _buyer(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    """A customer created in EximFlow: (id, legal name the import names it by)."""
    cust = await customer(client, ws)
    party = ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))
    return cust, str(party["legal_name"])


async def _import_invoice(
    client: httpx.AsyncClient, ws: Workspace, buyer: str, number: str = OLD_REF
) -> tuple[str, str]:
    """An invoice through the open-balance import (USD 1,500 issued 50 days ago, unpaid):
    (invoice id, import id)."""
    done, rows = await run(
        client,
        ws.headers(),
        ImportKind.OPEN_INVOICES,
        invoice_row(
            number,
            buyer=buyer,
            order_number="",
            shipment_number="",
            invoice_date=day(-50),
            due_date=day(10),
            invoice_amount="1500.00",
            outstanding_amount="1500.00",
        ),
    )
    assert done["summary"]["created"] == 1, rows
    return str(rows[0]["entity_id"]), str(done["id"])


async def _queue_as_before_the_fix(ws: Workspace, invoice_id: str, ref: str) -> uuid.UUID:
    """A sales voucher item queued for an imported invoice before imports were skipped."""

    async def queue(engine: TallySyncEngine) -> uuid.UUID:
        item, _ = await engine._ensure(
            kind=SyncKind.SALES_VOUCHER,
            source_type=INVOICE,
            source_id=uuid.UUID(invoice_id),
            key=sales_key(uuid.UUID(invoice_id)),
            ref=ref,
        )
        return item.id

    return await _with_engine(ws, queue)


async def _reconcile_invoice(ws: Workspace, invoice_id: str) -> None:
    await _with_engine(ws, lambda e: e.reconcile(INVOICE, uuid.UUID(invoice_id)))


def _entries(items: list[dict[str, Any]]) -> list[tuple[str, str, str | None]]:
    return [(i["kind"], i["status"], i["error_code"]) for i in items]


async def test_ac1_imported_invoice_not_queued(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    invoice_id, _ = await _import_invoice(client, ws, buyer)
    await reconcile(ws)
    # The worker reconciles the invoice (as any later invoice event would make it do).
    await _reconcile_invoice(ws, invoice_id)
    await _reconcile_invoice(ws, invoice_id)
    assert await sync_log(client, ws, source_type="invoice", source_id=invoice_id) == []
    assert await sync_log(client, ws, kind="sales_voucher") == []


async def test_ac3_live_invoice_still_queued(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    cust, buyer = await _buyer(client, ws)
    imported_id, _ = await _import_invoice(client, ws, buyer)
    so = await sales_order(client, ws, cust, currency="INR")
    live = await invoice(client, ws, so["id"])
    await reconcile(ws)
    await _reconcile_invoice(ws, imported_id)
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert (sales["source_id"], sales["status"]) == (live["id"], "pending")
    assert sales["source_ref"] == live["ref"]
    # The customer's ledger goes with it, and the bridge gets the live invoice's voucher only.
    [job] = (await lease(client, token))["jobs"]
    ops = sorted(i["op"] for i in job["items"])
    assert ops == ["ledger.upsert", "voucher.create"]
    [voucher] = [i for i in job["items"] if i["op"] == "voucher.create"]
    assert voucher["voucher"]["number"] == live["ref"]
    assert await sync_log(client, ws, source_type="invoice", source_id=imported_id) == []


async def test_ac4_pending_dropped_sent_kept(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    pending_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0001")
    sent_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0002")
    pending_item = await _queue_as_before_the_fix(ws, pending_inv, "OLD-INV-0001")
    sent_item = await _queue_as_before_the_fix(ws, sent_inv, "OLD-INV-0002")
    await execute(
        ws,
        "UPDATE tally_sync_items SET status = 'succeeded', succeeded_at = now() WHERE id = :id",
        id=sent_item,
    )
    await _reconcile_invoice(ws, pending_inv)
    with capture_logs() as logs:
        # A logger bound now writes to the capture (the app caches loggers on first use).
        engine_module._log = structlog.get_logger("tally.engine").bind()
        try:
            await _reconcile_invoice(ws, sent_inv)
        finally:
            engine_module._log = structlog.get_logger("tally.engine")

    [dropped] = await sync_log(client, ws, source_type="invoice", source_id=pending_inv)
    assert dropped["id"] == str(pending_item)
    assert (dropped["status"], dropped["error_code"]) == ("cancelled", IMPORTED_OPENING_BALANCE)
    assert dropped["error_message"] == copy.TALLY_SYNC_ERRORS[IMPORTED_OPENING_BALANCE]

    [kept] = await sync_log(client, ws, source_type="invoice", source_id=sent_inv)
    assert (kept["id"], kept["status"], kept["error_code"]) == (str(sent_item), "succeeded", None)
    warnings = [e for e in logs if e["event"] == "tally_imported_record_already_sent"]
    assert len(warnings) == 1
    [warning] = warnings
    assert warning["log_level"] == "warning"
    assert warning["item_id"] == str(sent_item)
    # Left for the accountant: no cancellation is queued either.
    assert await sync_log(client, ws, kind="cancel_voucher") == []


async def test_ac5_build_refuses_imported(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    invoice_id, _ = await _import_invoice(client, ws, buyer)
    item_id = await _queue_as_before_the_fix(ws, invoice_id, OLD_REF)

    async def build(engine: TallySyncEngine) -> None:
        item = await engine._r.items.get_one(item_id)
        assert isinstance(item, TallySyncItem)
        await engine.build(item, {}, await engine.mapping())

    with pytest.raises(ResolvedError) as refused:
        await _with_engine(ws, build)
    assert refused.value.code == IMPORTED_OPENING_BALANCE
    assert refused.value.status.value == "cancelled"

    # Through the bridge: nothing is handed out and the item is resolved as dropped.
    assert (await lease(client, token))["jobs"] == []
    [entry] = await sync_log(client, ws, source_type="invoice", source_id=invoice_id)
    assert _entries([entry]) == [("sales_voucher", "cancelled", IMPORTED_OPENING_BALANCE)]
    assert entry["error_message"] == copy.TALLY_SYNC_ERRORS[IMPORTED_OPENING_BALANCE]
    assert entry["attempts"] == 0


async def test_ac6_other_tenant_import_ignored(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    token = await ready(client, ws)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency="INR")
    live = await invoice(client, ws, so["id"])
    # The other workspace has an imported record naming the same UUID.
    _, other_buyer = await _buyer(client, other_ws)
    _, import_id = await _import_invoice(client, other_ws, other_buyer)
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        s.add(
            ImportedRecord(
                tenant_id=other_ws.tenant_id,
                import_id=uuid.UUID(import_id),
                kind=ImportKind.OPEN_INVOICES.value,
                subject_type="invoice",
                subject_id=uuid.UUID(live["id"]),
                row_numbers=[2],
            )
        )

    async def imported(engine: TallySyncEngine) -> bool:
        return await engine._imported(INVOICE, uuid.UUID(live["id"]))

    assert await _with_engine(other_ws, imported) is True
    assert await _with_engine(ws, imported) is False

    await reconcile(ws)
    await _reconcile_invoice(ws, live["id"])
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert (sales["source_id"], sales["status"]) == (live["id"], "pending")
    [job] = (await lease(client, token))["jobs"]
    [voucher] = [i for i in job["items"] if i["op"] == "voucher.create"]
    assert voucher["voucher"]["number"] == live["ref"]
