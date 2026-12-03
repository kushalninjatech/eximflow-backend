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
    INVOICE_IMPORTED,
    ResolvedError,
    TallySyncEngine,
    sales_key,
)
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import day, invoice_row, run
from tests.integration.payments.money_support import allocate, note
from tests.integration.payments.support import API, customer, invoice, ok, payment, sales_order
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


async def _voucher_ops(client: httpx.AsyncClient, token: str) -> list[dict[str, Any]]:
    """The voucher operations one lease hands the bridge."""
    jobs = (await lease(client, token))["jobs"]
    return [i for job in jobs for i in job["items"] if str(i["op"]).startswith("voucher.")]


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


async def test_ac2_imported_note_and_payment_not_queued(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Notes and receipts are never imported themselves; one against an imported invoice is
    never posted (Tally's opening bill is not EximFlow's to post against) and waits for a
    person with a reason that says to post it by hand."""
    token = await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    invoice_id, _ = await _import_invoice(client, ws, buyer)
    cn = await note(client, ws, invoice_id, "credit", "100.00")
    dn = await note(client, ws, invoice_id, "debit", "50.00")
    pay = await payment(client, ws, "200.00")
    await allocate(client, ws, pay["id"], invoice_id, "200.00")
    await reconcile(ws)
    await _reconcile_invoice(ws, invoice_id)

    # The bridge is handed no voucher: no note, no receipt, no sales voucher for the old
    # invoice (the customer's own ledger follows the normal party rules).
    assert await _voucher_ops(client, token) == []
    entries = await sync_log(client, ws)
    vouchers = [e for e in entries if e["kind"] not in ("export_masters", "ledger")]
    assert sorted(_entries(vouchers)) == [
        ("credit_note_voucher", "needs_attention", INVOICE_IMPORTED),
        ("debit_note_voucher", "needs_attention", INVOICE_IMPORTED),
        ("receipt_voucher", "needs_attention", INVOICE_IMPORTED),
    ]
    message = copy.TALLY_SYNC_ERRORS[INVOICE_IMPORTED].format(ref=OLD_REF)
    assert {e["error_message"] for e in vouchers} == {message}
    assert message.startswith(f"{OLD_REF} came in as an opening balance")
    assert "by hand" in message
    assert {e["source_id"] for e in vouchers if e["kind"] != "receipt_voucher"} == {
        cn["id"],
        dn["id"],
    }
    assert all(e["attempts"] == 0 for e in vouchers)
    assert await sync_log(client, ws, source_type="invoice", source_id=invoice_id) == []
    # A later lease still sends no voucher (the entries wait for a person, not for a retry).
    assert await _voucher_ops(client, token) == []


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


async def test_ac4_pending_dropped_sent_kept(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    pending_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0001")
    sent_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0002")
    doubt_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0003")
    expired_inv, _ = await _import_invoice(client, ws, buyer, "OLD-INV-0004")
    pending_item = await _queue_as_before_the_fix(ws, pending_inv, "OLD-INV-0001")
    sent_item = await _queue_as_before_the_fix(ws, sent_inv, "OLD-INV-0002")
    doubt_item = await _queue_as_before_the_fix(ws, doubt_inv, "OLD-INV-0003")
    expired_item = await _queue_as_before_the_fix(ws, expired_inv, "OLD-INV-0004")
    await execute(
        ws,
        "UPDATE tally_sync_items SET status = 'succeeded', succeeded_at = now() WHERE id = :id",
        id=sent_item,
    )
    # Sent, but the bridge never got Tally's answer: it may already be a voucher in Tally.
    await execute(
        ws,
        "UPDATE tally_sync_items SET status = 'needs_attention', attempts = 1, "
        "error_code = 'in_doubt', error_message = 'unknown' WHERE id = :id",
        id=doubt_item,
    )
    # A lease ran out without a report and the item went back to the queue.
    await execute(
        ws,
        "UPDATE tally_sync_items SET attempts = 1 WHERE id = :id",
        id=expired_item,
    )
    await _reconcile_invoice(ws, pending_inv)
    with capture_logs() as logs:
        # A logger bound now writes to the capture (the app caches loggers on first use);
        # monkeypatch puts the engine's own logger back afterwards.
        monkeypatch.setattr(engine_module, "_log", structlog.get_logger("tally.engine").bind())
        for kept_inv in (sent_inv, doubt_inv, expired_inv):
            await _reconcile_invoice(ws, kept_inv)

    [dropped] = await sync_log(client, ws, source_type="invoice", source_id=pending_inv)
    assert dropped["id"] == str(pending_item)
    assert (dropped["status"], dropped["error_code"]) == ("cancelled", IMPORTED_OPENING_BALANCE)
    assert dropped["error_message"] == copy.TALLY_SYNC_ERRORS[IMPORTED_OPENING_BALANCE]

    [kept] = await sync_log(client, ws, source_type="invoice", source_id=sent_inv)
    assert (kept["id"], kept["status"], kept["error_code"]) == (str(sent_item), "succeeded", None)
    [doubt] = await sync_log(client, ws, source_type="invoice", source_id=doubt_inv)
    assert (doubt["id"], doubt["status"], doubt["error_code"]) == (
        str(doubt_item),
        "needs_attention",
        "in_doubt",
    )
    [expired] = await sync_log(client, ws, source_type="invoice", source_id=expired_inv)
    assert (expired["id"], expired["status"], expired["error_code"]) == (
        str(expired_item),
        "pending",
        None,
    )
    warnings = [e for e in logs if e["event"] == "tally_imported_record_already_sent"]
    assert all(w["log_level"] == "warning" for w in warnings)
    assert sorted(w["item_id"] for w in warnings) == sorted(
        str(i) for i in (sent_item, doubt_item, expired_item)
    )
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


async def test_ac5_build_holds_imported_item_a_bridge_already_took(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """An item whose lease ran out without a report may already be in Tally: `build` sends
    nothing and leaves it in doubt for a person instead of dropping it."""
    token = await ready(client, ws)
    _, buyer = await _buyer(client, ws)
    invoice_id, _ = await _import_invoice(client, ws, buyer)
    item_id = await _queue_as_before_the_fix(ws, invoice_id, OLD_REF)
    await execute(ws, "UPDATE tally_sync_items SET attempts = 1 WHERE id = :id", id=item_id)

    assert (await lease(client, token))["jobs"] == []
    [entry] = await sync_log(client, ws, source_type="invoice", source_id=invoice_id)
    assert (entry["id"], entry["status"], entry["error_code"]) == (
        str(item_id),
        "needs_attention",
        "in_doubt",
    )
    assert OLD_REF in entry["error_message"]
    assert entry["attempts"] == 1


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
