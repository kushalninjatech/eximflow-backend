"""More records into Tally (ADR 0116, 0117): cancellations after posting, debit notes, base-currency
receipts, linked ledgers, records before the sync start. All data is synthetic."""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import allocate, note, undo
from tests.integration.payments.support import (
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
    created,
    lease,
    ready,
    reconcile,
    report,
    set_mapping,
    sync_log,
)


async def _posted_invoice(
    client: httpx.AsyncClient, ws: Workspace, token: str, *, currency: str = "USD"
) -> dict[str, Any]:
    """An invoice whose ledger and sales voucher are already in Tally."""
    if currency != "INR":
        await post(
            client,
            FX,
            {"base": currency, "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"},
            ws.headers(),
        )
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency=currency)
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-20")
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])
    return inv


async def _only_job(client: httpx.AsyncClient, token: str) -> dict[str, Any]:
    [job] = (await lease(client, token))["jobs"]
    return dict(job)


async def test_an_invoice_cancelled_after_posting_is_cancelled_in_tally(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    inv = await _posted_invoice(client, ws, token)
    r = await client.post(
        f"{INVOICES}/{inv['id']}/transitions",
        json={"to": "cancelled", "reason": "order withdrawn by the buyer"},
        headers=if_match(ws.headers(), inv["version"]),
    )
    ok(r)
    await reconcile(ws)
    job = await _only_job(client, token)
    [cancel] = job["items"]
    assert cancel["cancel"] == {
        "type": "Sales",
        "number": inv["ref"],
        "date": "2026-11-20",
        "narration": "Cancelled in EximFlow: order withdrawn by the buyer",
    }
    await report(
        client, token, job["id"], [{"id": cancel["id"], "outcome": "cancelled", "tally_id": "1"}]
    )
    [entry] = await sync_log(client, ws, kind="cancel_voucher")
    assert entry["status"] == "succeeded"
    assert entry["voucher_number"] == inv["ref"]


async def test_an_invoice_cancelled_before_posting_is_never_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await ready(client, ws)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency="INR")
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-20")
    await reconcile(ws)
    ok(
        await client.post(
            f"{INVOICES}/{inv['id']}/transitions",
            json={"to": "cancelled", "reason": "duplicate"},
            headers=if_match(ws.headers(), inv["version"]),
        )
    )
    await reconcile(ws)
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert (sales["status"], sales["error_code"]) == ("cancelled", "cancelled_before_sent")
    assert await sync_log(client, ws, kind="cancel_voucher") == []


async def test_a_reversed_receipt_already_in_tally_is_cancelled_there(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    inv = await _posted_invoice(client, ws, token, currency="INR")
    pay = await payment(client, ws, "1000.00", currency="INR")
    alloc = await allocate(client, ws, pay["id"], inv["id"], "1000.00")
    await reconcile(ws)
    job = await _only_job(client, token)
    [receipt] = job["items"]
    body = receipt["voucher"]
    # All in base: bank and party match exactly, no forex line.
    assert [(e["ledger"], e["side"], e["amount"]) for e in body["entries"]] == [
        ("HDFC Current A/c", "debit", "1000.00"),
        (body["entries"][1]["ledger"], "credit", "1000.00"),
    ]
    await report(client, token, job["id"], [created(receipt["id"])])
    allocation_id = alloc["payment"]["allocations"][0]["id"]
    await undo(client, ws, alloc["payment"], allocation_id, reason="wrong invoice")
    await reconcile(ws)
    job = await _only_job(client, token)
    [cancel] = job["items"]
    assert cancel["op"] == "voucher.cancel"
    assert cancel["cancel"]["number"] == body["number"]
    assert cancel["cancel"]["narration"] == "Cancelled in EximFlow: wrong invoice"


async def test_a_second_receipt_gets_the_next_number_and_the_rest_of_the_bill(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    inv = await _posted_invoice(client, ws, token)
    first = await payment(client, ws, "0.01")
    await allocate(client, ws, first["id"], inv["id"], "0.01")
    second = await payment(client, ws, "12449.99")
    await allocate(client, ws, second["id"], inv["id"], "12449.99")
    await reconcile(ws)
    job = await _only_job(client, token)
    receipts = {i["voucher"]["number"]: i["voucher"] for i in job["items"]}
    assert set(receipts) == {f"{inv['ref']}/R1", f"{inv['ref']}/R2"}

    def party_amount(v: dict[str, Any]) -> str:
        return str(next(e["amount"] for e in v["entries"] if e["is_party"]))

    # V(0.01) = 0.84, then V(12450.00) - V(0.01): the two clear the booked bill exactly.
    assert party_amount(receipts[f"{inv['ref']}/R1"]) == "0.84"
    assert party_amount(receipts[f"{inv['ref']}/R2"]) == "1048911.66"


async def test_debit_note_adds_to_the_bill(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws)
    inv = await _posted_invoice(client, ws, token, currency="INR")
    dn = await note(client, ws, inv["id"], "debit", "590.00", tax_amount="90.00")
    await reconcile(ws)
    job = await _only_job(client, token)
    [item] = job["items"]
    v = item["voucher"]
    assert v["type"] == "Debit Note"
    assert v["number"] == dn["ref"]
    assert [(e["ledger"], e["side"], e["amount"]) for e in v["entries"]] == [
        ("Other Income", "credit", "500.00"),
        ("GST", "credit", "90.00"),
        (v["entries"][2]["ledger"], "debit", "590.00"),
    ]
    assert v["entries"][2]["bills"] == [
        {"name": inv["ref"], "type": "Agst Ref", "amount": "590.00"}
    ]


async def test_a_linked_ledger_is_used_and_never_created_or_altered(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws)
    cust = await customer(client, ws)
    await set_mapping(client, ws, party_ledgers={cust: "Rhein Chemie (Old Books)"})
    so = await sales_order(client, ws, cust, currency="INR")
    await invoice(client, ws, so["id"], issue_date="2026-11-20")
    await reconcile(ws)
    job = await _only_job(client, token)
    ops = [i["op"] for i in job["items"]]
    assert ops == ["voucher.create"]
    [voucher] = job["items"]
    assert voucher["voucher"]["entries"][0]["ledger"] == "Rhein Chemie (Old Books)"
    [ledger] = await sync_log(client, ws, kind="ledger")
    assert (ledger["status"], ledger["error_code"]) == ("succeeded", "matched_existing_ledger")


async def test_a_receipt_for_an_invoice_before_the_sync_start_needs_a_person(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws, sync_from="2026-11-25")
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency="INR")
    inv = await invoice(client, ws, so["id"], issue_date="2026-11-20")
    pay = await payment(client, ws, "100.00", currency="INR", value_date="2026-12-01")
    await allocate(client, ws, pay["id"], inv["id"], "100.00")
    await reconcile(ws)
    await lease(client, token)
    [receipt] = await sync_log(client, ws, kind="receipt_voucher")
    assert receipt["status"] == "needs_attention"
    assert receipt["error_code"] == "invoice_not_synced"
    assert receipt["error_message"].startswith(f"{inv['ref']} is dated before Tally sync starts")
    assert await sync_log(client, ws, kind="sales_voucher") == []
