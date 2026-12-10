"""Supplier bills and payments out become Tally purchase and payment vouchers (ADR 0732), over
HTTP and against the real database: events -> timer -> sync items -> lease -> result. All data is
synthetic."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

from app.core.constants import Role
from app.services.accounting import hooks as accounting_hooks
from app.services.tally import hooks as tally_hooks
from tests.access_support import GSTIN
from tests.integration.buying.support import (
    BILLS,
    masters,
    po_line,
    receipt_line,
    receive,
    warehouse,
)
from tests.integration.conftest import Workspace
from tests.integration.money.support import outgoing, party
from tests.integration.payments.support import API, FX, ok, post
from tests.integration.tally.support import (
    MAPPINGS,
    SYNC_LOG,
    TALLY,
    created,
    execute,
    lease,
    mappings,
    ready,
    reconcile,
    report,
    scalar,
    set_mapping,
    sync_log,
)

SYNC = f"{TALLY}/sync"
OTHER_STATE_GSTIN = "24KCNJD4522E4Z1"  # Gujarat; GSTIN is Maharashtra (27)
PURCHASE_MAPPING: dict[str, Any] = {
    "purchase_ledger": "Purchases",
    "expense_ledger": "Freight Expenses",
    "input_tax_ledger": "Input VAT",
    "input_igst_ledger": "Input IGST",
    "input_cgst_ledger": "Input CGST",
    "input_sgst_ledger": "Input SGST",
}


async def _our_gstin(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{API}/registrations",
        json={"type_code": "GSTIN", "number": GSTIN},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text


async def _supplier(
    ws: Workspace,
    client: httpx.AsyncClient,
    *,
    gstin: str | None = GSTIN,
    roles: list[str] | None = None,
) -> str:
    sup = await party(client, ws, "Shree Polymers Synthetic", roles or ["supplier"], country="IN")
    if gstin is not None:
        await execute(
            ws,
            "UPDATE parties SET tax_ids = CAST(:t AS jsonb) WHERE id = :id",
            t=json.dumps([{"type": "GSTIN", "value": gstin}]),
            id=sup,
        )
    return sup


async def _bill(
    client: httpx.AsyncClient,
    ws: Workspace,
    supplier_id: str,
    amount: str = "1000.00",
    tax: str = "180.00",
    *,
    currency: str = "INR",
    bill_date: str = "2026-11-28",
    approve: bool = True,
) -> dict[str, Any]:
    body = {
        "kind": "service",
        "supplier_id": supplier_id,
        "supplier_bill_number": f"GJ/{uuid.uuid4().hex[:6].upper()}",
        "bill_date": bill_date,
        "currency": currency,
        "lines": [
            {
                "cost_category": "freight",
                "description": "Ocean freight NSA-HAM 1x40HC",
                "amount": amount,
                "tax_amount": tax,
            }
        ],
    }
    made = ok(await client.post(BILLS, json=body, headers=ws.headers()), 201)
    return made if not approve else await _move(client, ws, made, "approved")


async def _move(
    client: httpx.AsyncClient, ws: Workspace, bill: dict[str, Any], to: str, reason: str = "Fixing"
) -> dict[str, Any]:
    body: dict[str, Any] = {"to": to}
    if to != "approved" or reason != "Fixing":
        body["reason"] = reason
    r = await client.post(f"{BILLS}/{bill['id']}/transitions", json=body, headers=ws.headers())
    return dict(ok(r))


def _items(leased: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for job in leased["jobs"] for i in job["items"]]


def _lines(voucher: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(e["ledger"], e["side"], e["amount"]) for e in voucher["entries"]]


async def _kinds(client: httpx.AsyncClient, ws: Workspace, kind: str) -> list[dict[str, Any]]:
    return [i for i in await sync_log(client, ws, limit=200) if i["kind"] == kind]


def _job(leased: dict[str, Any]) -> dict[str, Any]:
    [job] = leased["jobs"]
    return dict(job)


async def _ack(client: httpx.AsyncClient, token: str, job: dict[str, Any]) -> None:
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])


async def test_approved_bill_posts_purchase_voucher(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    same = await _supplier(ws, client)
    bill = await _bill(client, ws, same)
    other = await _supplier(ws, client, gstin=OTHER_STATE_GSTIN)
    inter = await _bill(client, ws, other, tax="90.00")
    await reconcile(ws)

    pending = await _kinds(client, ws, "purchase_voucher")
    assert [(i["status"], i["source_type"]) for i in pending] == [("pending", "vendor_bill")] * 2
    job = _job(await lease(client, token))
    items = job["items"]
    assert sorted(i["op"] for i in items) == ["ledger.upsert"] * 2 + ["voucher.create"] * 2
    parents = {i["ledger"]["parent"] for i in items if i["op"] == "ledger.upsert"}
    assert parents == {"Sundry Creditors"}
    vouchers = {i["voucher"]["number"]: i["voucher"] for i in items if i["op"] == "voucher.create"}
    intra = vouchers[bill["ref"]]
    assert intra["type"] == "Purchase"
    assert intra["date"] == "2026-11-28"
    assert _lines(intra)[:3] == [
        ("Freight Expenses", "debit", "1000.00"),
        ("Input CGST", "debit", "90.00"),
        ("Input SGST", "debit", "90.00"),
    ]
    party_line = intra["entries"][3]
    assert (party_line["side"], party_line["amount"], party_line["is_party"]) == (
        "credit",
        "1180.00",
        True,
    )
    assert party_line["bills"] == [
        {"name": bill["supplier_bill_number"], "type": "New Ref", "amount": "1180.00"}
    ]
    assert _lines(vouchers[inter["ref"]])[:2] == [
        ("Freight Expenses", "debit", "1000.00"),
        ("Input IGST", "debit", "90.00"),
    ]
    await _ack(client, token, job)
    done = await _kinds(client, ws, "purchase_voucher")
    assert {i["status"] for i in done} == {"succeeded"}
    assert {i["voucher_type"] for i in done} == {"Purchase"}


async def test_rate_missing_waits(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    bill = await _bill(client, ws, await _supplier(ws, client), currency="USD")
    await reconcile(ws)
    job = _job(await lease(client, token))
    assert [i["op"] for i in job["items"]] == ["ledger.upsert"]
    await _ack(client, token, job)
    [item] = await _kinds(client, ws, "purchase_voucher")
    assert (item["status"], item["error_code"]) == ("needs_attention", "rate_missing")
    assert "USD" in item["error_message"]
    assert item["source_ref"] == bill["ref"]

    rate = {"base": "USD", "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"}
    await post(client, FX, {**rate, "source": "reference"}, ws.headers())
    await set_mapping(client, ws, **PURCHASE_MAPPING)  # saving a mapping retries waiting items
    job = _job(await lease(client, token))
    [voucher] = [i["voucher"] for i in job["items"] if i["op"] == "voucher.create"]
    assert _lines(voucher)[:3] == [
        ("Freight Expenses", "debit", "84250.00"),
        ("Input CGST", "debit", "7582.50"),
        ("Input SGST", "debit", "7582.50"),
    ]
    assert voucher["entries"][3]["amount"] == "99415.00"
    assert "84.25" in voucher["narration"]


async def test_payment_waits_for_its_bill_voucher(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    sup = await _supplier(ws, client)
    bill = await _bill(client, ws, sup)
    first = await outgoing(client, ws, sup, "400.00", currency="INR", vendor_bill_id=bill["id"])
    first = await _record(client, ws, first)
    second = await outgoing(client, ws, sup, "780.00", currency="INR", vendor_bill_id=bill["id"])
    second = await _record(client, ws, second)
    advance = await outgoing(client, ws, sup, "250.00", currency="INR")
    advance = await _record(client, ws, advance)
    await reconcile(ws)

    payments = await _kinds(client, ws, "payment_voucher")
    assert [(i["status"], i["source_type"]) for i in payments] == [
        ("pending", "outgoing_payment")
    ] * 3
    # The bridge takes two items: the supplier's ledger and the bill. Payments wait their turn.
    job = _job(await lease(client, token, limit=2))
    assert sorted(i["op"] for i in job["items"]) == ["ledger.upsert", "voucher.create"]
    assert {i["status"] for i in await _kinds(client, ws, "payment_voucher")} == {"pending"}
    await _ack(client, token, job)

    job = _job(await lease(client, token))
    vouchers = {i["voucher"]["number"]: i["voucher"] for i in job["items"]}
    assert set(vouchers) == {first["ref"], second["ref"], advance["ref"]}
    one = vouchers[first["ref"]]
    assert one["type"] == "Payment"
    assert _lines(one) == [
        (one["entries"][0]["ledger"], "debit", "400.00"),
        ("HDFC Current A/c", "credit", "400.00"),
    ]
    assert one["entries"][0]["bills"] == [
        {"name": bill["supplier_bill_number"], "type": "Agst Ref", "amount": "400.00"}
    ]
    assert vouchers[second["ref"]]["entries"][0]["amount"] == "780.00"  # 400 + 780 = the bill
    on_account = vouchers[advance["ref"]]["entries"][0]
    assert on_account["bills"] == [{"name": advance["ref"], "type": "New Ref", "amount": "250.00"}]


async def _record(
    client: httpx.AsyncClient, ws: Workspace, payment: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/outgoing-payments/{payment['id']}/transitions",
        json={"to": "recorded"},
        headers={**ws.headers(), "If-Match": f'W/"{payment["version"]}"'},
    )
    return dict(ok(r))


async def test_draft_cancel_and_reapprove(client: httpx.AsyncClient, ws: Workspace) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    sup = await _supplier(ws, client)
    bill = await _bill(client, ws, sup)
    await reconcile(ws)
    [only] = await _kinds(client, ws, "purchase_voucher")
    assert only["status"] == "pending"

    # Back to draft before it was sent: the item is never sent.
    await _move(client, ws, bill, "draft")
    await reconcile(ws)
    [dropped] = await _kinds(client, ws, "purchase_voucher")
    assert (dropped["status"], dropped["error_code"]) == ("cancelled", "cancelled_before_sent")

    # Approved again: a new item (a new key).
    await _move(client, ws, bill, "approved")
    await reconcile(ws)
    items = await _kinds(client, ws, "purchase_voucher")
    assert sorted(i["status"] for i in items) == ["cancelled", "pending"]
    job = _job(await lease(client, token))
    assert sorted(i["op"] for i in job["items"]) == ["ledger.upsert", "voucher.create"]
    await _ack(client, token, job)

    # In Tally already: going back to draft queues a cancellation of that voucher.
    await _move(client, ws, bill, "draft")
    await reconcile(ws)
    [cancel] = await _kinds(client, ws, "cancel_voucher")
    assert (cancel["status"], cancel["source_type"]) == ("pending", "vendor_bill")

    # Approved a third time: the new voucher (same number) waits for that cancellation.
    await _move(client, ws, bill, "approved")
    await reconcile(ws)
    assert len(await _kinds(client, ws, "purchase_voucher")) == 3
    job = _job(await lease(client, token))
    [cancelling] = job["items"]
    assert cancelling["op"] == "voucher.cancel"
    assert cancelling["cancel"]["number"] == bill["ref"]
    await report(
        client,
        token,
        job["id"],
        [{"id": cancelling["id"], "outcome": "cancelled", "tally_id": "7"}],
    )
    job = _job(await lease(client, token))
    [again] = job["items"]
    assert (again["op"], again["voucher"]["number"]) == ("voucher.create", bill["ref"])

    # A recorded payment that is cancelled before it was sent is never sent.
    paid = await _record(client, ws, await outgoing(client, ws, sup, "100.00", currency="INR"))
    await reconcile(ws)
    r = await client.post(
        f"{API}/outgoing-payments/{paid['id']}/transitions",
        json={"to": "cancelled", "reason": "Bank returned the transfer"},
        headers={**ws.headers(), "If-Match": f'W/"{paid["version"]}"'},
    )
    ok(r)
    await reconcile(ws)
    [payment_item] = await _kinds(client, ws, "payment_voucher")
    assert (payment_item["status"], payment_item["error_code"]) == (
        "cancelled",
        "cancelled_before_sent",
    )


async def test_missing_mapping_and_gst_problems(client: httpx.AsyncClient, ws: Workspace) -> None:
    without_expense = {k: v for k, v in PURCHASE_MAPPING.items() if k != "expense_ledger"}
    token = await ready(client, ws, **without_expense)
    # No GSTIN of ours yet: which state the bill belongs to is not known.
    state = await _bill(client, ws, await _supplier(ws, client))
    # An Indian supplier without a GSTIN, with tax on the bill.
    no_gstin = await _bill(client, ws, await _supplier(ws, client, gstin=None))
    await reconcile(ws)
    await lease(client, token)
    by_ref = {i["source_ref"]: i for i in await _kinds(client, ws, "purchase_voucher")}
    assert by_ref[state["ref"]]["error_code"] == "gst_state_unknown"
    assert state["ref"] in by_ref[state["ref"]]["error_message"]
    assert by_ref[no_gstin["ref"]]["error_code"] == "supplier_gstin_missing"
    assert "has no GSTIN" in by_ref[no_gstin["ref"]]["error_message"]

    # A mapping field the voucher needs is empty.
    await _our_gstin(client, ws)
    needs = await _bill(client, ws, await _supplier(ws, client))
    await reconcile(ws)
    await _ack(client, token, _job(await lease(client, token)))
    item = next(
        i for i in await _kinds(client, ws, "purchase_voucher") if i["source_ref"] == needs["ref"]
    )
    assert (item["status"], item["error_code"]) == ("needs_attention", "mapping_missing")
    assert "expense ledger" in item["error_message"]
    status = ok(await client.get(TALLY, headers=ws.headers()))
    assert any("expense ledger" in m for m in status["missing_mappings"])

    await set_mapping(client, ws, **PURCHASE_MAPPING)
    job = _job(await lease(client, token))
    [voucher] = [i["voucher"] for i in job["items"] if i["op"] == "voucher.create"]
    assert voucher["number"] == needs["ref"]


async def test_supplier_ledger_group_and_no_accounting_timer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    both = await _supplier(ws, client, roles=["supplier", "customer"])
    await _bill(client, ws, both)
    await reconcile(ws)
    job = _job(await lease(client, token))
    ledgers = [i["ledger"] for i in job["items"] if i["op"] == "ledger.upsert"]
    # One ledger, under the customer group: the party is a customer too.
    assert [entry["parent"] for entry in ledgers] == ["Sundry Debtors"]
    assert "vendor_bill.approved" in tally_hooks.PURCHASE_EVENT_SOURCES
    assert "vendor_bill.approved" not in accounting_hooks.EVENT_SOURCES
    assert "outgoing_payment.recorded" not in accounting_hooks.EVENT_SOURCES
    assert await scalar(ws, "SELECT count(*) FROM timers WHERE kind = 'accounting.reconcile'") == 0


async def test_sync_now_queues_bills_and_payments(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await ready(client, ws, **PURCHASE_MAPPING, sync_from="2026-11-01")
    await _our_gstin(client, ws)
    sup = await _supplier(ws, client)
    good = await _bill(client, ws, sup)
    await _bill(client, ws, sup, bill_date="2026-10-15")  # before sync_from
    await _bill(client, ws, sup, approve=False)  # a draft
    paid = await _record(client, ws, await outgoing(client, ws, sup, "100.00", currency="INR"))
    # Another workspace's bill, with sync off there.
    await _bill(client, other_ws, await _supplier(other_ws, client))
    assert await _kinds(client, ws, "purchase_voucher") == []  # no timer has run

    ok(await client.post(SYNC, headers=ws.headers()))
    bills = await _kinds(client, ws, "purchase_voucher")
    assert [(i["source_id"], i["status"]) for i in bills] == [(good["id"], "pending")]
    payments = await _kinds(client, ws, "payment_voucher")
    assert [(i["source_id"], i["status"]) for i in payments] == [(paid["id"], "pending")]
    assert await _kinds(client, other_ws, "purchase_voucher") == []
    # Run again: nothing new.
    ok(await client.post(SYNC, headers=ws.headers()))
    assert len(await _kinds(client, ws, "purchase_voucher")) == 1
    assert len(await _kinds(client, ws, "payment_voucher")) == 1


async def test_other_workspace_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    await _bill(client, ws, await _supplier(ws, client))
    await reconcile(ws)
    [item] = await _kinds(client, ws, "purchase_voucher")
    assert (
        ok(await client.get(f"{SYNC_LOG}/{item['id']}", headers=ws.headers()))["id"] == item["id"]
    )
    assert (
        await client.get(f"{SYNC_LOG}/{item['id']}", headers=other_ws.headers())
    ).status_code == 404

    current, etag = await mappings(client, ws)
    assert current["purchase_ledger"] == "Purchases"
    assert current["supplier_group"] == "Sundry Creditors"
    assert current["purchase_voucher_type"] == "Purchase"
    assert current["payment_voucher_type"] == "Payment"
    body = {
        k: v
        for k, v in current.items()
        if k
        not in {"version", "tax_label", "base_currency", "masters_synced_at", "tally", "updated_at"}
    }
    body["purchase_ledger"] = "Purchases (Trading)"
    admin = await ws.add_member(Role.ADMIN)
    denied = await client.put(MAPPINGS, json=body, headers={**admin, "If-Match": etag})
    assert denied.status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    saved = await client.put(MAPPINGS, json=body, headers={**finance, "If-Match": etag})
    assert ok(saved)["purchase_ledger"] == "Purchases (Trading)"


async def test_sync_now_backfills_a_bill_approved_again(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await ready(client, ws, **PURCHASE_MAPPING)
    await _our_gstin(client, ws)
    bill = await _bill(client, ws, await _supplier(ws, client))
    await reconcile(ws)
    [first] = await _kinds(client, ws, "purchase_voucher")
    # Back to draft and approved again, and the timers for both events never ran.
    await _move(client, ws, bill, "draft")
    await _move(client, ws, bill, "approved")

    ok(await client.post(SYNC, headers=ws.headers()))
    items = await _kinds(client, ws, "purchase_voucher")
    assert sorted(i["status"] for i in items) == ["cancelled", "pending"]
    assert next(i for i in items if i["status"] == "cancelled")["id"] == first["id"]
    # Nothing more to do on a second run.
    ok(await client.post(SYNC, headers=ws.headers()))
    assert len(await _kinds(client, ws, "purchase_voucher")) == 2


async def test_goods_bill_uses_the_delivery_locations_gstin(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token = await ready(client, ws, **PURCHASE_MAPPING)
    plant = await warehouse(client, ws, "WH-GJ")
    depot = await warehouse(client, ws, "WH-MH")
    # Two states: the delivery location's GSTIN (27) decides, not "the only one".
    for number, location in ((GSTIN, depot), (OTHER_STATE_GSTIN, plant)):
        r = await client.post(
            f"{API}/registrations",
            json={"type_code": "GSTIN", "number": number, "location_id": location},
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text
    m = await masters(client, ws)
    await execute(
        ws,
        "UPDATE parties SET tax_ids = CAST(:t AS jsonb) WHERE id = :id",
        t=json.dumps([{"type": "GSTIN", "value": GSTIN}]),
        id=m.local_supplier,
    )
    po = ok(
        await client.post(
            f"{API}/orders/purchase-orders",
            json={
                "supplier_id": m.local_supplier,
                "currency": "INR",
                "ship_to_location_id": depot,
                "lines": [po_line(m.sorbitol)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    po = ok(
        await client.post(
            f"{API}/orders/purchase-orders/{po['id']}/transitions",
            json={"to": "issued"},
            headers=ws.headers(),
        )
    )
    await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "400")])
    made = ok(
        await client.post(
            BILLS,
            json={
                "purchase_order_id": po["id"],
                "supplier_bill_number": f"GJ/{uuid.uuid4().hex[:6].upper()}",
                "bill_date": "2026-11-28",
                "tax_amount": "180.00",
                "lines": [
                    {
                        "purchase_order_line_id": po["lines"][0]["id"],
                        "quantity": "400",
                        "unit_price": "2.5000",
                    }
                ],
            },
            headers=ws.headers(),
        ),
        201,
    )
    bill = await _move(client, ws, made, "approved", "Approved with a reason")
    await reconcile(ws)
    job = _job(await lease(client, token))
    [voucher] = [i["voucher"] for i in job["items"] if i["op"] == "voucher.create"]
    assert voucher["number"] == bill["ref"]
    assert _lines(voucher)[:3] == [
        ("Purchases", "debit", "1000.00"),
        ("Input CGST", "debit", "90.00"),
        ("Input SGST", "debit", "90.00"),
    ]
    assert voucher["entries"][3]["amount"] == "1180.00"
