"""Domain events → timer → sync items → lease → result, against the real database (ADR 0116).
All data is synthetic."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import allocate, note, undo
from tests.integration.payments.support import FX, customer, invoice, payment, post, sales_order
from tests.integration.tally.support import (
    created,
    lease,
    ready,
    reconcile,
    report,
    scalar,
    set_mapping,
    sync_log,
)

SYNC_LOG_URL = "/api/v1/integrations/tally/sync-log"
USD_RATE = {"base": "USD", "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"}


async def _usd_invoice(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, dict[str, Any]]:
    await post(client, FX, {**USD_RATE, "source": "reference"}, ws.headers())
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-20")
    return cust, inv


def _items(leased: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for job in leased["jobs"] for i in job["items"]]


async def test_invoice_to_sales_voucher_with_its_customer_ledger_first(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    cust, inv = await _usd_invoice(client, ws)
    assert await reconcile(ws) >= 2  # party.created and invoice.issued

    log = await sync_log(client, ws)
    kinds = sorted((i["kind"], i["status"]) for i in log)
    assert ("ledger", "pending") in kinds
    assert ("sales_voucher", "pending") in kinds

    leased = await lease(client, token)
    [job] = leased["jobs"]
    assert job["company"] == "Meridian Exports Synthetic Pvt Ltd"
    ops = [i["op"] for i in job["items"]]
    assert ops == ["ledger.upsert", "voucher.create"]
    ledger, voucher = job["items"]
    assert ledger["ledger"]["action"] == "create"
    assert ledger["ledger"]["parent"] == "Sundry Debtors"
    assert ledger["ledger"]["country"] == "Germany"
    name = ledger["ledger"]["name"]
    body = voucher["voucher"]
    assert body["type"] == "Sales"
    assert body["number"] == inv["ref"]
    assert body["date"] == "2026-11-20"
    assert body["entries"] == [
        {
            "ledger": name,
            "side": "debit",
            "amount": "1048912.50",
            "is_party": True,
            "bills": [{"name": inv["ref"], "type": "New Ref", "amount": "1048912.50"}],
        },
        {
            "ledger": "Export Sales",
            "side": "credit",
            "amount": "1048912.50",
            "is_party": False,
            "bills": [],
        },
    ]

    result = await report(client, token, job["id"], [created(ledger["id"]), created(voucher["id"])])
    assert [i["status"] for i in result["items"]] == ["succeeded", "succeeded"]
    assert result["released"] == []
    assert (
        await scalar(ws, "SELECT ledger_name FROM tally_party_ledgers WHERE party_id = :p", p=cust)
        == name
    )
    done = {i["kind"]: i for i in await sync_log(client, ws, status="succeeded")}
    assert done["sales_voucher"]["voucher_number"] == inv["ref"]
    assert done["sales_voucher"]["tally_id"] == "101"
    # Nothing left to lease.
    assert (await lease(client, token))["jobs"] == []


async def test_receipt_with_charges_and_forex_after_the_sales_voucher(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    _, inv = await _usd_invoice(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])

    pay = await payment(
        client,
        ws,
        "12430.00",
        bank_reference="SWIFT-SYN-001",
        converted_amount="1046606.00",
        converted_currency="INR",
        fx_rate="84.20",
        fx_rate_date="2026-12-01",
    )
    await allocate(client, ws, pay["id"], inv["id"], "12430.00", charges="20.00")
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    [receipt] = job["items"]
    body = receipt["voucher"]
    assert body["type"] == "Receipt"
    assert body["number"] == f"{inv['ref']}/R1"
    assert body["date"] == "2026-12-01"
    assert [(e["ledger"], e["side"], e["amount"]) for e in body["entries"]] == [
        ("HDFC Current A/c", "debit", "1046606.00"),
        ("Bank Charges", "debit", "1684.00"),
        ("Forex Gain/Loss", "debit", "622.50"),
        (body["entries"][3]["ledger"], "credit", "1048912.50"),
    ]
    assert body["entries"][3]["bills"] == [
        {"name": inv["ref"], "type": "Agst Ref", "amount": "1048912.50"}
    ]


async def test_credit_note_and_cancellation_after_posting(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    _, inv = await _usd_invoice(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])

    cn = await note(client, ws, inv["id"], "credit", "450.00", reason="short supply")
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    [item] = job["items"]
    entries = item["voucher"]["entries"]
    assert item["voucher"]["type"] == "Credit Note"
    assert item["voucher"]["number"] == cn["ref"]
    first = entries[0]
    assert (first["ledger"], first["side"], first["amount"]) == (
        "Sales Returns",
        "debit",
        str((Decimal("450.00") * Decimal("84.25")).quantize(Decimal("0.01"))),
    )
    await report(client, token, job["id"], [created(item["id"], "102")])

    # Cancelling the note after it reached Tally cancels the voucher there.
    r = await client.patch(
        f"/api/v1/invoices/{inv['id']}/notes/{cn['id']}",
        json={"status": "cancelled", "cancel_reason": "raised in error"},
        headers={**ws.headers(), "If-Match": f'W/"{cn["version"]}"'},
    )
    assert r.status_code == 200, r.text
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    [cancel] = job["items"]
    assert cancel["op"] == "voucher.cancel"
    assert cancel["cancel"] == {
        "type": "Credit Note",
        "number": cn["ref"],
        "date": cn["note_date"],
        "narration": "Cancelled in EximFlow: raised in error",
    }


async def test_a_reversed_allocation_never_sent_is_dropped(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    _, inv = await _usd_invoice(client, ws)
    pay = await payment(client, ws, "1000.00")
    alloc = await allocate(client, ws, pay["id"], inv["id"], "1000.00")
    await reconcile(ws)
    allocation_id = alloc["payment"]["allocations"][0]["id"]
    await undo(client, ws, alloc["payment"], allocation_id, reason="wrong buyer")
    await reconcile(ws)
    receipts = await sync_log(client, ws, kind="receipt_voucher")
    assert [(r["status"], r["error_code"]) for r in receipts] == [
        ("cancelled", "cancelled_before_sent")
    ]
    leased = _items(await lease(client, token))
    assert all(i["op"] != "voucher.cancel" for i in leased)


async def test_nothing_is_queued_while_sync_is_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await set_mapping(client, ws, enabled=False)
    await _usd_invoice(client, ws)
    assert await reconcile(ws) == 0
    assert await sync_log(client, ws) == []


async def test_records_before_sync_from_are_not_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await ready(client, ws, sync_from="2026-11-21")
    await _usd_invoice(client, ws)
    await reconcile(ws)
    assert [i["kind"] for i in await sync_log(client, ws)] == ["ledger", "export_masters"]


async def test_a_missing_rate_waits_with_a_readable_reason_then_retries(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-20")
    await reconcile(ws)
    leased = _items(await lease(client, token))
    assert [i["op"] for i in leased] == ["ledger.upsert"]
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert sales["status"] == "needs_attention"
    assert sales["error_code"] == "rate_missing"
    assert sales["error_message"] == (
        "Add the USD to INR exchange rate for 2026-11-20 (or up to 31 days before) "
        f"to book {inv['ref']} in Tally."
    )
    assert sales["can_retry"] is True

    await post(client, FX, {**USD_RATE, "source": "bank"}, ws.headers())
    r = await client.post(f"{SYNC_LOG_URL}/{sales['id']}/retry", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    assert r.json()["generation"] == 1


async def test_a_missing_ledger_mapping_is_requeued_when_the_mapping_is_saved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws, sales_ledger=None)
    await _usd_invoice(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    assert [i["op"] for i in job["items"]] == ["ledger.upsert"]
    await report(client, token, job["id"], [created(job["items"][0]["id"])])
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert sales["status"] == "needs_attention"
    assert sales["error_message"] == (
        "Choose the sales ledger in Tally settings, then this is sent by itself."
    )
    status = (await client.get("/api/v1/integrations/tally", headers=ws.headers())).json()
    assert status["missing_mappings"] == [sales["error_message"]]

    await set_mapping(client, ws, sales_ledger="Export Sales")
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert sales["status"] == "pending"
    leased = _items(await lease(client, token))
    assert [i["op"] for i in leased] == ["voucher.create"]
