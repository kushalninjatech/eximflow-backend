"""`POST /integrations/tally/sync` ("Sync now", TLY-01, #29): everything finalised that is not in
Tally yet is queued, once. All data is synthetic."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_queue
from app.clients.queue.fake import FakeTaskQueue
from app.core.constants import Role, TaskQueueName
from app.core.integration_constants import ImportKind
from app.services.tally import service as tally_service
from app.services.tally.service import TALLY_SYNC_TASK, run_sync_backfill
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import day, invoice_row, run
from tests.integration.payments.money_support import allocate, note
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
from tests.integration.tally.support import (
    TALLY,
    ctx,
    lease,
    ready,
    scalar,
    set_mapping,
    sync_log,
)

SYNC = f"{TALLY}/sync"
USD_RATE = {"base": "USD", "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"}
VOUCHERS = {"sales_voucher", "credit_note_voucher", "debit_note_voucher", "receipt_voucher"}


async def _invoice(
    client: httpx.AsyncClient, ws: Workspace, cust: str, **kw: Any
) -> dict[str, Any]:
    so = await sales_order(client, ws, cust)
    return await invoice(client, ws, so["id"], **{"issue_date": "2026-11-20", **kw})


async def _records(client: httpx.AsyncClient, ws: Workspace) -> list[dict[str, Any]]:
    """3 finalised invoices, 1 credit note and 2 payments, made while sync is still off (no
    timer queued anything)."""
    await post(client, FX, {**USD_RATE, "source": "reference"}, ws.headers())
    cust = await customer(client, ws)
    invs = [await _invoice(client, ws, cust) for _ in range(3)]
    await note(client, ws, invs[0]["id"], "credit", "450.00", reason="short supply")
    for inv in invs[:2]:
        pay = await payment(client, ws, "1000.00")
        await allocate(client, ws, pay["id"], inv["id"], "1000.00")
    return invs


async def _vouchers(client: httpx.AsyncClient, ws: Workspace) -> list[dict[str, Any]]:
    return [i for i in await sync_log(client, ws, limit=200) if i["kind"] in VOUCHERS]


async def _sync(
    client: httpx.AsyncClient, ws: Workspace, code: int = 200, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    return ok(await client.post(SYNC, headers=headers or ws.headers()), code)


async def test_ac1_queues_missing(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    await _records(client, ws)
    assert await _vouchers(client, ws) == []  # no domain-event timer has run

    status = await _sync(client, ws)

    items = await _vouchers(client, ws)
    assert sorted(i["kind"] for i in items) == sorted(
        ["sales_voucher"] * 3 + ["credit_note_voucher"] + ["receipt_voucher"] * 2
    )
    assert {i["status"] for i in items} == {"pending"}
    assert status["connection"] == "online"
    assert status["counts"]["pending"] >= 6
    # The bridge gets the vouchers with the customer's ledger first.
    ops = [i["op"] for job in (await lease(client, token))["jobs"] for i in job["items"]]
    assert ops.count("voucher.create") == 6
    assert "ledger" in {i["kind"] for i in await sync_log(client, ws, limit=200)}


async def test_ac2_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ready(client, ws)
    await _records(client, ws)
    first = await _sync(client, ws)
    ids = sorted(i["id"] for i in await sync_log(client, ws, limit=200))
    second = await _sync(client, ws)
    assert sorted(i["id"] for i in await sync_log(client, ws, limit=200)) == ids
    assert second["counts"] == first["counts"]
    assert len(await _vouchers(client, ws)) == 6


async def test_ac3_excluded_records(client: httpx.AsyncClient, ws: Workspace) -> None:
    await ready(client, ws)
    await set_mapping(client, ws, sync_from="2026-10-01")
    cust = await customer(client, ws)
    good = await _invoice(client, ws, cust)
    early = await _invoice(client, ws, cust, issue_date="2026-09-15")  # before sync_from
    await _invoice(client, ws, cust, issue_date="2026-11-21", draft=True)  # a draft
    doomed = await _invoice(client, ws, cust, issue_date="2026-11-22", draft=True)
    r = await client.post(
        f"{INVOICES}/{doomed['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised by mistake"},
        headers=if_match(ws.headers(), doomed["version"]),
    )
    ok(r)
    # An invoice that came in through an opening-balance import is already in the books.
    done, rows = await run(
        client,
        ws.headers(),
        ImportKind.OPEN_INVOICES,
        invoice_row(
            "OLD-INV-0001",
            buyer=str(
                ok(await client.get(f"{API}/parties/{cust}", headers=ws.headers()))["legal_name"]
            ),
            order_number="",
            shipment_number="",
            invoice_date=day(-50),
            due_date=day(10),
            invoice_amount="1500.00",
            outstanding_amount="1500.00",
        ),
    )
    assert done["summary"]["created"] == 1, rows
    imported_id = str(rows[0]["entity_id"])
    # A note and a payment on the imported invoice, and on the one before sync_from.
    await note(client, ws, imported_id, "credit", "50.00", reason="old")
    pay = await payment(client, ws, "100.00")
    await allocate(client, ws, pay["id"], imported_id, "100.00")
    await note(client, ws, early["id"], "credit", "40.00", reason="early")
    pay = await payment(client, ws, "100.00")
    await allocate(client, ws, pay["id"], early["id"], "100.00")
    # ... and a note and a payment on the good invoice, which are queued.
    await note(client, ws, good["id"], "debit", "30.00", reason="late charge")
    pay = await payment(client, ws, "200.00")
    await allocate(client, ws, pay["id"], good["id"], "200.00")

    await _sync(client, ws)

    items = await _vouchers(client, ws)
    assert sorted(i["kind"] for i in items) == [
        "debit_note_voucher",
        "receipt_voucher",
        "sales_voucher",
    ]
    assert {i["party_id"] for i in items} == {cust}
    sales = next(i for i in items if i["kind"] == "sales_voucher")
    assert sales["source_id"] == good["id"]


async def test_ac4_not_mapped_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = ok(await client.post(SYNC, headers=ws.headers()), 409)
    assert body["details"]["code"] == "tally_not_mapped"
    # Saved but switched off is not mapped either.
    await set_mapping(client, ws, enabled=False)
    assert ok(await client.post(SYNC, headers=ws.headers()), 409)["details"]["code"] == (
        "tally_not_mapped"
    )


@pytest.fixture
def queue(app: FastAPI) -> FakeTaskQueue:
    fake = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: fake
    return fake


async def test_ac5_large_backfill_queued(
    client: httpx.AsyncClient,
    ws: Workspace,
    queue: FakeTaskQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tally_service, "SYNC_INLINE_LIMIT", 2)
    await ready(client, ws)
    await _records(client, ws)

    status = await _sync(client, ws, 202)

    assert status["enabled"] is True
    assert await _vouchers(client, ws) == []  # nothing yet: a worker does it
    [task] = queue.enqueued
    assert (task.task, task.queue, task.ctx.tenant_id) == (
        TALLY_SYNC_TASK,
        TaskQueueName.INTEGRATIONS,
        ws.tenant_id,
    )
    # A second click while the run waits queues nothing new.
    await _sync(client, ws, 202)
    assert len(queue.enqueued) == 1

    assert await run_sync_backfill(task.ctx, ws.sessions) == 6
    items = await _vouchers(client, ws)
    assert sorted(i["kind"] for i in items) == sorted(
        ["sales_voucher"] * 3 + ["credit_note_voucher"] + ["receipt_voucher"] * 2
    )
    # Run again (at-least-once delivery): the same items, and a new click runs inline.
    assert await run_sync_backfill(task.ctx, ws.sessions) == 0
    assert len(await _vouchers(client, ws)) == 6
    await _sync(client, ws, 200)
    assert len(queue.enqueued) == 1


@pytest.mark.parametrize(
    ("role", "code"),
    [(Role.FINANCE, 200), (Role.ADMIN, 403), (Role.SALES, 403), (Role.VIEWER, 403)],
)
async def test_ac6_permission_and_audit(
    client: httpx.AsyncClient, ws: Workspace, role: Role, code: int
) -> None:
    await ready(client, ws)
    await _records(client, ws)
    headers = await ws.add_member(role)

    await _sync(client, ws, code, headers)

    audit = "SELECT count(*) FROM audit_log WHERE summary LIKE 'Tally sync requested%'"
    events = "SELECT count(*) FROM domain_events WHERE type = 'tally.sync_requested'"
    expected = 1 if code == 200 else 0
    assert await scalar(ws, audit) == expected
    assert await scalar(ws, events) == expected
    assert len(await _vouchers(client, ws)) == (6 if code == 200 else 0)
    if code == 200:
        changes = await scalar(
            ws, "SELECT changes::text FROM audit_log WHERE summary LIKE 'Tally sync requested%'"
        )
        assert '"candidates"' in changes


async def test_ac7_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await ready(client, ws)
    await ready(client, other_ws)
    await _records(client, other_ws)
    await _records(client, ws)

    await _sync(client, ws)

    assert len(await _vouchers(client, ws)) == 6
    assert await _vouchers(client, other_ws) == []
    assert (
        await scalar(
            other_ws, "SELECT count(*) FROM tally_sync_items WHERE kind <> 'export_masters'"
        )
        == 0
    )
    assert ctx(other_ws).tenant_id != ctx(ws).tenant_id
