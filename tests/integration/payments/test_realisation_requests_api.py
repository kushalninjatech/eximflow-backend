"""Extension, write-off and reduction requests (ADR 0375, RLS-05, #283): raising them against
open export invoices, the pack's rules and advisory limits, transitions, the effects of an
approval (deadlines moved; internal credit notes booked), refusals, tenant isolation and
permissions. All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import default_entity, dubai_entity, member_headers
from tests.integration.payments.money_support import (
    PACKS,
    allocate,
    ebrc_json,
    ebrc_record,
    get,
    import_ebrcs,
    rows,
    scalar,
)
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)

URL = f"{API}/realisation-requests"
LATER = "2027-12-31"  # after the 9-month deadline of an invoice dated 2026-12-01 (2027-09-01)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- builders


async def _receivable(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    total: str = "1000.00",
    paid: str | None = None,
    currency: str = "USD",
    price: str = "12.4500",
    issue_date: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """One export invoice on a shipment; `paid` of it received (one realisation record). The
    order (and so its shipment and invoice) is in `entity_id`, else the default entity."""
    cust = await customer(client, ws)
    so_kw: dict[str, Any] = {"entity_id": entity_id} if entity_id else {}
    so = await sales_order(client, ws, cust, currency=currency, price=price, **so_kw)
    ship = await shipment(client, ws, cust, so["id"])
    body: dict[str, Any] = {"shipment_id": ship["id"], "amount": total}
    if issue_date:
        body["issue_date"] = issue_date
    inv = await invoice(client, ws, so["id"], **body)
    records: list[str] = []
    if paid:
        p = await payment(
            client, ws, paid, currency=currency, bank_reference=f"FT-{uuid.uuid4().hex[:8]}"
        )
        records = (await allocate(client, ws, p["id"], inv["id"], paid))["realisation_ids"]
    return {"invoice": inv, "records": records, "shipment": ship}


async def _name_bill(ws: Workspace, record_id: str, bill: str) -> None:
    await rows(
        ws,
        "UPDATE realisation_records SET declaration_ref = :bill WHERE id = :id RETURNING id",
        bill=bill,
        id=record_id,
    )


async def _create(
    client: httpx.AsyncClient,
    ws: Workspace,
    body: dict[str, Any],
    *,
    code: int = 201,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = {"reason": "Buyer's bank delayed under an LC discrepancy (synthetic)", **body}
    return ok(await client.post(URL, json=payload, headers=headers or ws.headers()), code)


async def _patch(
    client: httpx.AsyncClient,
    ws: Workspace,
    req: dict[str, Any],
    body: dict[str, Any],
    *,
    code: int = 200,
    version: int | None = None,
) -> dict[str, Any]:
    r = await client.patch(
        f"{URL}/{req['id']}",
        json=body,
        headers=if_match(ws.headers(), req["version"] if version is None else version),
    )
    return ok(r, code)


async def _sent(client: httpx.AsyncClient, ws: Workspace, req: dict[str, Any]) -> dict[str, Any]:
    return await _patch(client, ws, req, {"status": "sent"})


async def _record(client: httpx.AsyncClient, ws: Workspace, record_id: str) -> dict[str, Any]:
    page = await get(client, f"{REALISATION}?status=open&status=complete", ws.headers())
    return next(r for r in page["items"] if r["id"] == record_id)


async def _invoice(client: httpx.AsyncClient, ws: Workspace, invoice_id: str) -> dict[str, Any]:
    return await get(client, f"{INVOICES}/{invoice_id}", ws.headers())


async def _outbox(ws: Workspace) -> int:
    return int(await scalar(ws, "SELECT count(*) FROM outbox"))


async def _events(ws: Workspace, subject_id: str) -> list[str]:
    found = await rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY id",
        id=subject_id,
    )
    return [r[0] for r in found]


# ---------------------------------------------------------------- AC1: raising an extension


async def test_extension_for_two_open_records_is_a_numbered_draft(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    b = await _receivable(client, ws, paid="250.00")
    await _name_bill(ws, a["records"][0], "SB 1234567")
    await _name_bill(ws, b["records"][0], "SB 1234568")
    r = await client.post(
        URL,
        json={
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"], b["invoice"]["id"]],
            "realisation_ids": [a["records"][0], b["records"][0]],
            "reason": "Buyer's bank delayed under LC discrepancy",
            "requested_date": LATER,
        },
        headers=ws.headers(),
    )
    req = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert req["ref"].startswith("RRQ/26-27/")
    assert (req["kind"], req["kind_label"], req["status"], req["status_label"]) == (
        "extension",
        "Extension of time",
        "draft",
        "Draft",
    )
    assert sorted(req["realisation_ids"]) == sorted([a["records"][0], b["records"][0]])
    assert sorted(req["declaration_refs"]) == ["SB 1234567", "SB 1234568"]
    assert sorted(req["invoice_ids"]) == sorted([a["invoice"]["id"], b["invoice"]["id"]])
    assert (req["requested_date"], req["amount"], req["currency"]) == (LATER, None, "USD")
    assert req["outstanding"] == "1350.0000"  # 600 + 750 still owed
    assert req["warnings"] == []
    assert req["authority"] == "Authorised Dealer (AD) bank"
    assert (req["extended_deadline"], req["bank_reference"], req["decided_on"]) == (
        None,
        None,
        None,
    )
    assert await _events(ws, req["id"]) == ["realisation_request.created"]
    audit = await rows(ws, "SELECT action FROM audit_log WHERE subject_id = :id", id=req["id"])
    assert [a[0] for a in audit] == ["create"]
    assert await get(client, f"{URL}/{req['id']}", ws.headers()) == req


async def test_a_request_without_records_and_refs_in_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws)
    first = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER},
    )
    b = await _receivable(client, ws)
    second = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [b["invoice"]["id"]], "requested_date": LATER},
    )
    assert first["realisation_ids"] == []
    assert first["declaration_refs"] == []
    assert int(second["ref"][-4:]) == int(first["ref"][-4:]) + 1


# ---------------------------------------------------------------- AC2: approving an extension


async def test_approved_extension_moves_both_deadlines_with_a_timeline_entry(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    b = await _receivable(client, ws, paid="250.00")
    records = [a["records"][0], b["records"][0]]
    assert (await _record(client, ws, records[0]))["deadline"] == "2027-09-01"
    req = await _create(
        client,
        ws,
        {
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"], b["invoice"]["id"]],
            "realisation_ids": records,
            "requested_date": LATER,
        },
    )
    req = await _sent(client, ws, req)
    assert (req["status"], req["status_label"], req["version"]) == ("sent", "Sent to bank", 2)
    outbox = await _outbox(ws)
    done = await _patch(
        client,
        ws,
        req,
        {"status": "approved", "bank_reference": "ADB/EXT/0042", "decided_on": "2026-11-30"},
    )
    assert (done["status"], done["extended_deadline"], done["decided_on"]) == (
        "approved",
        LATER,
        "2026-11-30",
    )
    assert done["bank_reference"] == "ADB/EXT/0042"
    for record_id in records:
        record = await _record(client, ws, record_id)
        assert record["deadline"] == LATER
        assert record["deadline_passed"] is False
        (timeline,) = await rows(
            ws, "SELECT timeline FROM realisation_records WHERE id = :id", id=record_id
        )
        entry = timeline[0][-1]
        assert (entry["stage"], entry["reference"], entry["occurred_on"]) == (
            "extension_approved",
            "ADB/EXT/0042",
            "2026-11-30",
        )
        assert (entry["deadline"], entry["previous_deadline"]) == (LATER, "2027-09-01")
        assert "realisation.extension_approved" in await _events(ws, record_id)
    assert await _events(ws, req["id"]) == [
        "realisation_request.created",
        "realisation_request.sent",
        "realisation_request.approved",
    ]
    # Recorded only: nothing is sent.
    assert await _outbox(ws) == outbox


async def test_approval_defaults_the_decision_date_and_needs_a_bank_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    req = await _create(
        client,
        ws,
        {
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"]],
            "realisation_ids": a["records"],
            "requested_date": LATER,
        },
    )
    req = await _sent(client, ws, req)
    refused = await _patch(client, ws, req, {"status": "approved"}, code=422)
    assert refused["details"]["code"] == "bank_reference_required"
    # Unchanged by the refusal.
    assert (await _record(client, ws, a["records"][0]))["deadline"] == "2027-09-01"
    req = await _patch(client, ws, req, {"bank_reference": "ADB-77"})
    done = await _patch(client, ws, req, {"status": "approved"})
    assert done["decided_on"] == "2026-12-01"


async def test_a_record_completed_meanwhile_keeps_its_deadline(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    req = await _create(
        client,
        ws,
        {
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"]],
            "realisation_ids": a["records"],
            "requested_date": LATER,
        },
    )
    req = await _sent(client, ws, req)
    await rows(
        ws,
        "UPDATE realisation_records SET status = 'complete', completed_at = now()"
        " WHERE id = :id RETURNING id",
        id=a["records"][0],
    )
    await _patch(client, ws, req, {"status": "approved", "bank_reference": "ADB-1"})
    assert (await _record(client, ws, a["records"][0]))["deadline"] == "2027-09-01"


async def test_rejected_and_withdrawn_change_nothing_on_the_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    body = {
        "kind": "extension",
        "invoice_ids": [a["invoice"]["id"]],
        "realisation_ids": a["records"],
        "requested_date": LATER,
    }
    req = await _sent(client, ws, await _create(client, ws, body))
    rejected = await _patch(
        client, ws, req, {"status": "rejected", "decision_note": "Reasons not accepted"}
    )
    assert (rejected["status"], rejected["decided_on"], rejected["extended_deadline"]) == (
        "rejected",
        "2026-12-01",
        None,
    )
    withdrawn = await _patch(client, ws, await _create(client, ws, body), {"status": "withdrawn"})
    assert withdrawn["status"] == "withdrawn"
    assert (await _record(client, ws, a["records"][0]))["deadline"] == "2027-09-01"
    inv = await _invoice(client, ws, a["invoice"]["id"])
    assert inv["outstanding_amount"] == "600.0000"


# ---------------------------------------------------------------- AC3: write-off / reduction


async def test_partial_write_off_books_credit_notes_in_invoice_order_exactly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    older = await _receivable(client, ws, total="300.00", issue_date="2026-11-20")
    newer = await _receivable(client, ws, total="500.00", paid="200.00", issue_date="2026-11-25")
    record_before = await _record(client, ws, newer["records"][0])
    req = await _create(
        client,
        ws,
        {
            "kind": "write_off",
            "invoice_ids": [newer["invoice"]["id"], older["invoice"]["id"]],
            "amount": "450.25",
        },
    )
    assert (req["amount"], req["outstanding"], req["requested_date"]) == (
        "450.2500",
        "600.0000",
        None,
    )
    # Allocation order: oldest invoice first, whatever order they were given in.
    assert req["invoice_ids"] == [older["invoice"]["id"], newer["invoice"]["id"]]
    req = await _sent(client, ws, req)
    outbox = await _outbox(ws)
    done = await _patch(
        client,
        ws,
        req,
        {"status": "approved", "bank_reference": "ADB/WO/9", "decided_on": "2026-12-01"},
    )
    assert done["status"] == "approved"
    first, second = done["invoices"]
    assert (first["credited_amount"], second["credited_amount"]) == ("300.0000", "150.2500")
    assert first["credit_note_ref"].startswith("CN/")
    assert sorted(done["credit_note_ids"]) == sorted(
        [first["credit_note_id"], second["credit_note_id"]]
    )
    inv_old = await _invoice(client, ws, older["invoice"]["id"])
    inv_new = await _invoice(client, ws, newer["invoice"]["id"])
    assert (inv_old["outstanding_amount"], inv_old["status"]) == ("0.0000", "credited")
    assert (inv_new["outstanding_amount"], inv_new["credited_amount"]) == (
        "149.7500",
        "150.2500",
    )
    owed_after = Decimal(inv_old["outstanding_amount"]) + Decimal(inv_new["outstanding_amount"])
    assert Decimal("600.00") - owed_after == Decimal("450.25")
    notes = await get(client, f"{INVOICES}/{newer['invoice']['id']}/notes", ws.headers())
    (note,) = notes["items"]
    assert (note["kind"], note["amount"], note["status"]) == ("credit", "150.2500", "issued")
    assert note["reason"] == (
        f"Write-off approved by Authorised Dealer (AD) bank ref ADB/WO/9 ({req['ref']})"
    )
    # Internal: nothing is sent to the buyer, and the realisation record is untouched.
    assert await _outbox(ws) == outbox
    record_after = await _record(client, ws, newer["records"][0])
    for field in ("amount", "status", "deadline", "current_stage", "version"):
        assert record_after[field] == record_before[field], field


async def test_write_off_leaves_ebrc_matching_of_the_received_part_unchanged(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _receivable(client, ws, total="1000.00", paid="400.00")
    req = await _create(
        client,
        ws,
        {"kind": "write_off", "invoice_ids": [made["invoice"]["id"]], "amount": "600.00"},
    )
    req = await _sent(client, ws, req)
    await _patch(client, ws, req, {"status": "approved", "bank_reference": "ADB-WO-1"})
    inv = await _invoice(client, ws, made["invoice"]["id"])
    # Settled by money and the write-off: paid, nothing left.
    assert (inv["outstanding_amount"], inv["status"]) == ("0.0000", "paid")
    data = ebrc_json(ebrc_record("SYN-WO-EBRC-1", "400.00", bill=made["invoice"]["ref"]))
    result = await import_ebrcs(client, ws, data)
    (cert,) = result["created"]
    assert cert["match_status"] == "matched"
    assert cert["realisation_ids"] == made["records"]
    assert (await _record(client, ws, made["records"][0]))["status"] == "complete"


async def test_reduction_is_booked_the_same_way_with_its_own_wording(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _receivable(client, ws, total="800.00")
    req = await _create(
        client,
        ws,
        {"kind": "reduction", "invoice_ids": [made["invoice"]["id"]], "amount": "80.00"},
    )
    assert req["kind_label"] == "Reduction in value"
    req = await _sent(client, ws, req)
    await _patch(client, ws, req, {"status": "approved", "bank_reference": "ADB-RD-3"})
    inv = await _invoice(client, ws, made["invoice"]["id"])
    assert (inv["outstanding_amount"], inv["status"]) == ("720.0000", "open")
    notes = await get(client, f"{INVOICES}/{made['invoice']['id']}/notes", ws.headers())
    assert notes["items"][0]["reason"].startswith("Reduction approved by")


async def test_amount_checks_on_raising_and_on_approval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _receivable(client, ws, total="500.00")
    inv_id = made["invoice"]["id"]
    above = await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [inv_id], "amount": "500.01"}, code=422
    )
    assert above["details"]["code"] == "amount_exceeds_outstanding"
    precision = await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [inv_id], "amount": "1.001"}, code=422
    )
    assert precision["details"]["code"] == "amount_precision"
    missing = await _create(client, ws, {"kind": "write_off", "invoice_ids": [inv_id]}, code=422)
    assert missing["details"]["code"] == "amount_required"
    dated = await _create(
        client,
        ws,
        {"kind": "write_off", "invoice_ids": [inv_id], "amount": "1", "requested_date": LATER},
        code=422,
    )
    assert dated["details"]["code"] == "field_not_for_kind"
    req = await _sent(
        client,
        ws,
        await _create(client, ws, {"kind": "write_off", "invoice_ids": [inv_id], "amount": "400"}),
    )
    # The buyer paid most of it meanwhile: the approved amount no longer fits.
    p = await payment(client, ws, "300.00", bank_reference="FT-LATE-1")
    await allocate(client, ws, p["id"], inv_id, "300.00")
    late = await _patch(
        client, ws, req, {"status": "approved", "bank_reference": "ADB-9"}, code=409
    )
    assert late["details"]["code"] == "amount_exceeds_outstanding"
    # The bank approved less: amount and decision in one write.
    done = await _patch(
        client, ws, req, {"status": "approved", "bank_reference": "ADB-9", "amount": "200.00"}
    )
    assert (done["amount"], done["invoices"][0]["credited_amount"]) == ("200.0000", "200.0000")
    assert (await _invoice(client, ws, inv_id))["outstanding_amount"] == "0.0000"


# ---------------------------------------------------------------- AC4: pack rules and limits


async def test_a_pack_without_a_rule_refuses_the_request(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    for kind, extra in (("extension", {"requested_date": LATER}), ("write_off", {"amount": "1"})):
        refused = await _create(
            client,
            other_ws,
            {"kind": kind, "invoice_ids": [str(uuid.uuid4())], **extra},
            code=409,
        )
        assert (refused["details"]["code"], refused["details"]["pack"]) == (
            "request_not_in_pack",
            "EU",  # Germany's workspace follows the EU pack
        )


async def test_above_the_pack_limit_is_recorded_with_a_cited_warning(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _receivable(client, ws, total="1500000.00", currency="INR", price="1500.0000")
    req = await _create(
        client,
        ws,
        {"kind": "write_off", "invoice_ids": [made["invoice"]["id"]], "amount": "25000.00"},
    )
    assert req["status"] == "draft"
    (warning,) = req["warnings"]
    assert warning["code"] == "above_pack_limit"
    assert (warning["limit"], warning["limit_value"], warning["unit"]) == (
        "declaration_threshold",
        "1000000",
        "INR",
    )
    assert warning["actual"] == "1500000.0000"
    assert warning["invoice_ref"] == made["invoice"]["ref"]
    assert warning["sources"][0].startswith("https://rbi.org.in/")
    assert (warning["accessed_on"], warning["verified"]) == ("2026-12-03", False)
    assert warning["message"].startswith(made["invoice"]["ref"])
    # Changing the amount re-checks the limits (still the same invoice value).
    changed = await _patch(client, ws, req, {"amount": "1000.00"})
    assert [w["code"] for w in changed["warnings"]] == ["above_pack_limit"]


async def test_within_the_limit_or_without_a_rate_to_compare(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    small = await _receivable(client, ws, total="90000.00", currency="INR", price="1500.0000")
    req = await _create(
        client,
        ws,
        {"kind": "reduction", "invoice_ids": [small["invoice"]["id"]], "amount": "500.00"},
    )
    assert req["warnings"] == []
    usd = await _receivable(client, ws, total="900.00")
    req = await _create(
        client,
        ws,
        {"kind": "reduction", "invoice_ids": [usd["invoice"]["id"]], "amount": "50.00"},
    )
    # No INR rate booked on the USD invoice: the threshold can't be compared, and says so.
    assert [w["code"] for w in req["warnings"]] == ["limit_not_checked"]


# ---------------------------------------------------------------- AC5: refusals


async def test_records_must_be_open_from_the_pack_and_of_the_invoices(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    b = await _receivable(client, ws, paid="100.00")
    body = {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER}
    other = await _create(client, ws, {**body, "realisation_ids": b["records"]}, code=422)
    assert other["details"]["code"] == "realisation_other_invoice"
    unknown = await _create(client, ws, {**body, "realisation_ids": [str(uuid.uuid4())]}, code=422)
    assert unknown["details"]["code"] == "realisation_not_found"
    await rows(
        ws,
        "UPDATE realisation_records SET pack_code = 'AE' WHERE id = :id RETURNING id",
        id=a["records"][0],
    )
    foreign = await _create(client, ws, {**body, "realisation_ids": a["records"]}, code=422)
    assert foreign["details"]["code"] == "realisation_other_pack"
    await rows(
        ws,
        "UPDATE realisation_records SET pack_code = 'IN', status = 'complete',"
        " completed_at = now() WHERE id = :id RETURNING id",
        id=a["records"][0],
    )
    closed = await _create(client, ws, {**body, "realisation_ids": a["records"]}, code=422)
    assert closed["details"]["code"] == "realisation_not_open"


async def test_invoices_must_be_open_known_and_in_one_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    usd = await _receivable(client, ws)
    eur = await _receivable(client, ws, currency="EUR")
    paid = await _receivable(client, ws, total="100.00", paid="100.00")
    body = {"kind": "extension", "requested_date": LATER}
    mixed = await _create(
        client, ws, {**body, "invoice_ids": [usd["invoice"]["id"], eur["invoice"]["id"]]}, code=422
    )
    assert mixed["details"]["code"] == "mixed_currency"
    settled = await _create(client, ws, {**body, "invoice_ids": [paid["invoice"]["id"]]}, code=422)
    assert settled["details"]["code"] == "invoice_not_open"
    unknown = await _create(client, ws, {**body, "invoice_ids": [str(uuid.uuid4())]}, code=422)
    assert unknown["details"]["code"] == "invoice_not_found"
    empty = await _create(client, ws, {**body, "invoice_ids": []}, code=422)
    assert empty["errors"]


async def test_extension_date_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await _receivable(client, ws, paid="400.00")
    body = {"kind": "extension", "invoice_ids": [a["invoice"]["id"]]}
    missing = await _create(client, ws, body, code=422)
    assert missing["details"]["code"] == "requested_date_required"
    same = await _create(client, ws, {**body, "requested_date": "2027-09-01"}, code=422)
    assert same["details"]["code"] == "requested_date_not_later"
    with_amount = await _create(
        client, ws, {**body, "requested_date": LATER, "amount": "5"}, code=422
    )
    assert with_amount["details"]["code"] == "field_not_for_kind"
    req = await _create(client, ws, {**body, "requested_date": LATER})
    earlier = await _patch(client, ws, req, {"requested_date": "2027-08-01"}, code=422)
    assert earlier["details"]["code"] == "requested_date_not_later"
    moved = await _patch(client, ws, req, {"requested_date": "2028-01-31", "reason": "Updated"})
    assert (moved["requested_date"], moved["reason"], moved["version"]) == (
        "2028-01-31",
        "Updated",
        2,
    )


async def test_one_live_request_per_kind_over_an_invoice_or_record(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws, paid="400.00")
    body = {
        "kind": "extension",
        "invoice_ids": [a["invoice"]["id"]],
        "realisation_ids": a["records"],
        "requested_date": LATER,
    }
    first = await _create(client, ws, body)
    again = await _create(client, ws, body, code=409)
    assert (again["details"]["code"], again["details"]["request"]) == (
        "request_exists",
        first["ref"],
    )
    # Another kind over the same invoice is fine.
    await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [a["invoice"]["id"]], "amount": "10"}
    )
    await _patch(client, ws, await _sent(client, ws, first), {"status": "withdrawn"})
    assert (await _create(client, ws, body))["status"] == "draft"


async def test_invalid_transitions_and_closed_requests(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws)
    req = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER},
    )
    skip = await _patch(client, ws, req, {"status": "approved", "bank_reference": "X"}, code=409)
    assert (skip["details"]["code"], skip["details"]["status"], skip["details"]["to"]) == (
        "invalid_transition",
        "draft",
        "approved",
    )
    reject = await _patch(client, ws, req, {"status": "rejected"}, code=409)
    assert reject["details"]["code"] == "invalid_transition"
    early = await _patch(client, ws, req, {"decided_on": "2026-12-01"}, code=422)
    assert early["details"]["code"] == "decided_on_without_decision"
    stale = req
    req = await _sent(client, ws, req)
    back = await _patch(client, ws, req, {"status": "draft"}, code=409)
    assert back["details"]["code"] == "invalid_transition"
    done = await _patch(client, ws, req, {"status": "approved", "bank_reference": "ADB-5"})
    after = await _patch(client, ws, done, {"status": "withdrawn"}, code=409)
    assert after["details"]["code"] == "invalid_transition"
    edit = await _patch(client, ws, done, {"reason": "Too late"}, code=409)
    assert (edit["details"]["code"], edit["details"]["status"]) == ("request_closed", "approved")
    # Status before version: an old ETag still gets the meaningful 409, not 412.
    old = await _patch(client, ws, stale, {"status": "sent"}, code=409)
    assert old["details"]["code"] == "invalid_transition"


async def test_if_match_is_required_and_checked(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await _receivable(client, ws)
    req = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER},
    )
    r = await client.patch(f"{URL}/{req['id']}", json={"status": "sent"}, headers=ws.headers())
    assert r.status_code == 428
    await _patch(client, ws, req, {"status": "sent"}, code=412, version=7)
    unchanged = await _patch(client, ws, req, {"reason": req["reason"]})
    assert unchanged["version"] == 1


async def test_idempotent_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await _receivable(client, ws)
    body = {
        "kind": "extension",
        "invoice_ids": [a["invoice"]["id"]],
        "requested_date": LATER,
        "reason": "Synthetic delay",
    }
    headers = {**ws.headers(), "Idempotency-Key": f"rrq-{uuid.uuid4().hex}"}
    first = ok(await client.post(URL, json=body, headers=headers), 201)
    second = ok(await client.post(URL, json=body, headers=headers), 201)
    assert first["id"] == second["id"]
    count = await scalar(
        ws,
        "SELECT count(*) FROM realisation_request_invoices WHERE invoice_id = :id",
        id=a["invoice"]["id"],
    )
    assert count == 1


async def test_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await _receivable(client, ws, paid="400.00")
    ext = await _create(
        client,
        ws,
        {
            "kind": "extension",
            "invoice_ids": [a["invoice"]["id"]],
            "realisation_ids": a["records"],
            "requested_date": LATER,
        },
    )
    wo = await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [a["invoice"]["id"]], "amount": "5"}
    )
    await _sent(client, ws, wo)
    page = await get(client, f"{URL}?limit=1", ws.headers())
    assert [i["id"] for i in page["items"]] == [wo["id"]]
    assert page["next_cursor"]
    rest = await get(client, f"{URL}?limit=1&cursor={page['next_cursor']}", ws.headers())
    assert [i["id"] for i in rest["items"]] == [ext["id"]]
    by_kind = await get(client, f"{URL}?kind=extension", ws.headers())
    assert [i["id"] for i in by_kind["items"]] == [ext["id"]]
    by_status = await get(client, f"{URL}?status=sent", ws.headers())
    assert [i["id"] for i in by_status["items"]] == [wo["id"]]
    by_record = await get(client, f"{URL}?realisation_id={a['records'][0]}", ws.headers())
    assert [i["id"] for i in by_record["items"]] == [ext["id"]]
    by_invoice = await get(client, f"{URL}?invoice_id={a['invoice']['id']}", ws.headers())
    assert {i["id"] for i in by_invoice["items"]} == {ext["id"], wo["id"]}
    bad = await client.get(f"{URL}?kind=gift", headers=ws.headers())
    assert bad.status_code == 422


# ---------------------------------------------------------------- AC6: the pack shows its rules


async def test_india_rules_appear_on_the_country_pack_with_sources(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pack = await get(client, f"{PACKS}/IN", ws.headers())
    rules = {r["kind"]: r for r in pack["realisation"]["requests"]}
    assert set(rules) == {"extension", "write_off", "reduction"}
    for rule in rules.values():
        assert rule["authority"] == "Authorised Dealer (AD) bank"
        assert rule["sources"]
        assert all(s.startswith("https://rbi.org.in/") for s in rule["sources"])
        assert (rule["accessed_on"], rule["verified"]) == ("2026-12-03", False)
        assert rule["verify"]
        for limit in rule["limits"]:
            assert limit["sources"]
            assert limit["accessed_on"] == "2026-12-03"
            assert limit["verified"] is False
    assert rules["extension"]["limits"] == []
    (limit,) = rules["write_off"]["limits"]
    assert (limit["key"], limit["value"], limit["currency"]) == (
        "declaration_threshold",
        "1000000",
        "INR",
    )


# ---------------------------------------------------------------- AC7: isolation and permissions


async def test_other_workspaces_cannot_see_or_change_a_request(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    a = await _receivable(client, ws)
    req = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER},
    )
    r = await client.get(f"{URL}/{req['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    r = await client.patch(
        f"{URL}/{req['id']}",
        json={"status": "sent"},
        headers=if_match(other_ws.headers(), req["version"]),
    )
    assert r.status_code == 404
    assert (await get(client, URL, other_ws.headers()))["items"] == []
    # The rows themselves are invisible under the other workspace's RLS context.
    rows_seen = await scalar(other_ws, "SELECT count(*) FROM realisation_requests")
    assert rows_seen == 0
    assert await scalar(other_ws, "SELECT count(*) FROM realisation_request_invoices") == 0
    assert await scalar(other_ws, "SELECT count(*) FROM realisation_request_links") == 0


async def test_a_workspace_cannot_name_another_workspaces_invoice(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: Any
) -> None:
    other_india = await make_workspace()
    theirs = await _receivable(client, other_india)
    refused = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [theirs["invoice"]["id"]], "requested_date": LATER},
        code=422,
    )
    assert refused["details"]["code"] == "invoice_not_found"


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_without_finance_read_nothing_is_visible(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    headers = await ws.add_member(role)
    assert (await client.get(URL, headers=headers)).status_code == 403
    r = await client.post(
        URL,
        json={"kind": "extension", "invoice_ids": [str(uuid.uuid4())], "reason": "x"},
        headers=headers,
    )
    assert r.status_code == 403


async def test_admin_reads_but_only_finance_writes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws)
    admin = await ws.add_member(Role.ADMIN)
    finance = await ws.add_member(Role.FINANCE)
    body = {"kind": "extension", "invoice_ids": [a["invoice"]["id"]], "requested_date": LATER}
    denied = await client.post(URL, json={**body, "reason": "x"}, headers=admin)
    assert denied.status_code == 403
    req = await _create(client, ws, body, headers=finance)
    assert (await client.get(f"{URL}/{req['id']}", headers=admin)).status_code == 200
    r = await client.patch(
        f"{URL}/{req['id']}", json={"status": "sent"}, headers=if_match(admin, req["version"])
    )
    assert r.status_code == 403
    r = await client.patch(
        f"{URL}/{req['id']}", json={"status": "sent"}, headers=if_match(finance, req["version"])
    )
    assert r.status_code == 200


async def test_a_request_belongs_to_its_invoices_entity_and_never_spans_two(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    india = await default_entity(client, ws)
    dxb = await dubai_entity(client, ws)
    home = await _receivable(client, ws)
    dubai = await _receivable(client, ws, entity_id=dxb["id"])
    assert (
        await scalar(
            ws, "SELECT entity_id::text FROM invoices WHERE id = :id", id=dubai["invoice"]["id"]
        )
        == dxb["id"]
    )
    both = [home["invoice"]["id"], dubai["invoice"]["id"]]
    for kind, extra in (("extension", {"requested_date": LATER}), ("write_off", {"amount": "1"})):
        refused = await _create(client, ws, {"kind": kind, "invoice_ids": both, **extra}, code=422)
        assert refused["details"]["code"] == "mixed_entity"
    assert await scalar(ws, "SELECT count(*) FROM realisation_requests") == 0
    mine = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [home["invoice"]["id"]], "requested_date": LATER},
    )
    theirs = await _create(
        client,
        ws,
        {"kind": "extension", "invoice_ids": [dubai["invoice"]["id"]], "requested_date": LATER},
    )
    assert (mine["entity_id"], theirs["entity_id"]) == (india["id"], dxb["id"])


async def test_a_member_limited_to_an_entity_sees_and_writes_only_its_requests(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    home = await _receivable(client, ws)
    dubai = await _receivable(client, ws, entity_id=dxb["id"])
    other = await _receivable(client, ws)
    india_req = await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [home["invoice"]["id"]], "amount": "10"}
    )
    dubai_req = await _create(
        client, ws, {"kind": "write_off", "invoice_ids": [dubai["invoice"]["id"]], "amount": "10"}
    )
    finance, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    # Reads: only the Dubai entity's request, by list, filter or id.
    listed = await get(client, URL, finance)
    assert [r["id"] for r in listed["items"]] == [dubai_req["id"]]
    by_invoice = await get(client, f"{URL}?invoice_id={home['invoice']['id']}", finance)
    assert by_invoice["items"] == []
    assert (await client.get(f"{URL}/{india_req['id']}", headers=finance)).status_code == 404
    seen = await get(client, f"{URL}/{dubai_req['id']}", finance)
    assert (seen["entity_id"], seen["amount"]) == (dxb["id"], "10.0000")
    # Writes: the other entity's request is not found; its invoices can't be named.
    r = await client.patch(
        f"{URL}/{india_req['id']}",
        json={"status": "sent"},
        headers=if_match(finance, india_req["version"]),
    )
    assert r.status_code == 404
    refused = await _create(
        client,
        ws,
        {"kind": "write_off", "invoice_ids": [other["invoice"]["id"]], "amount": "10"},
        code=422,
        headers=finance,
    )
    assert refused["details"]["code"] == "invoice_not_found"
    r = await client.patch(
        f"{URL}/{dubai_req['id']}",
        json={"status": "sent"},
        headers=if_match(finance, dubai_req["version"]),
    )
    assert ok(r)["status"] == "sent"
    # Nothing of the India request changed.
    assert (await get(client, f"{URL}/{india_req['id']}", ws.headers()))["status"] == "draft"


async def test_a_decision_date_cannot_be_in_the_future(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await _receivable(client, ws)
    req = await _sent(
        client,
        ws,
        await _create(
            client, ws, {"kind": "write_off", "invoice_ids": [a["invoice"]["id"]], "amount": "5"}
        ),
    )
    body = {"status": "approved", "bank_reference": "ADB/WO/1", "decided_on": "2026-12-02"}
    future = await _patch(client, ws, req, body, code=422)
    assert future["details"]["code"] == "decided_on_in_future"
    rejected = await _patch(
        client, ws, req, {"status": "rejected", "decided_on": "2026-12-02"}, code=422
    )
    assert rejected["details"]["code"] == "decided_on_in_future"
    still = await get(client, f"{URL}/{req['id']}", ws.headers())
    assert (still["status"], still["decided_on"], still["credit_note_ids"]) == ("sent", None, [])
    done = await _patch(client, ws, req, {**body, "decided_on": "2026-12-01"})
    assert (done["status"], done["decided_on"]) == ("approved", "2026-12-01")


async def test_unknown_request_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    missing = ok(await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers()), 404)
    assert missing["detail"] == "Realisation request not found."
