"""Invoice drafts, finalising, cancelling, and credit and debit notes over HTTP (ADR 0102):
numbering at finalise, exact balances, If-Match, idempotency, permissions, audit."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import (
    allocate,
    finalize,
    get,
    note,
    rows,
    scalar,
)
from tests.integration.payments.support import (
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _draft(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    return await invoice(client, ws, so["id"], draft=True, **kw)


async def _timers(ws: Workspace, invoice_id: str, status: str = "pending") -> int:
    return int(
        await scalar(
            ws,
            "SELECT count(*) FROM timers WHERE subject_id = :id AND status = :s",
            id=invoice_id,
            s=status,
        )
    )


# ---------------------------------------------------------------- drafts


async def test_a_draft_has_no_number_and_is_not_a_receivable(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    assert (draft["status"], draft["ref"], draft["finalized_at"]) == ("draft", None, None)
    assert draft["bucket"] is None
    assert await _timers(ws, draft["id"]) == 0
    summary = await get(client, f"{PAYMENTS}/summary", ws.headers())
    assert summary["money_in_motion"] == []
    listed = await get(client, f"{INVOICES}?status=draft", ws.headers())
    assert [i["id"] for i in listed["items"]] == [draft["id"]]


async def test_finalize_numbers_locks_and_starts_collections(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    issued = await finalize(client, ws, draft)
    assert issued["status"] == "open"
    assert issued["ref"].startswith("INV/26-27/")
    assert issued["finalized_at"] is not None
    assert issued["version"] == draft["version"] + 1
    assert await _timers(ws, draft["id"]) >= 1
    again = await client.post(
        f"{INVOICES}/{draft['id']}/finalize",
        json={},
        headers=if_match(ws.headers(), issued["version"]),
    )
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "invoice_not_draft"
    locked = await client.patch(
        f"{INVOICES}/{draft['id']}",
        json={"notes": "late change"},
        headers=if_match(ws.headers(), issued["version"]),
    )
    assert locked.status_code == 409
    assert locked.json()["details"]["code"] == "invoice_locked"
    events = await rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY id",
        id=draft["id"],
    )
    assert [e[0] for e in events][-1] == "invoice.issued"


async def test_numbers_have_no_gaps_when_drafts_are_cancelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    first = await invoice(client, ws, so["id"], draft=True, amount="1000.00")
    second = await invoice(client, ws, so["id"], draft=True, amount="1000.00")
    r = await client.post(
        f"{INVOICES}/{first['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised by mistake"},
        headers=if_match(ws.headers(), first["version"]),
    )
    assert ok(r)["status"] == "cancelled"
    issued = await finalize(client, ws, second)
    direct = await invoice(client, ws, so["id"], amount="100.00")
    seq = [int(x["ref"].rsplit("/", 1)[1]) for x in (issued, direct)]
    assert seq[1] == seq[0] + 1


async def test_patch_a_draft(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws, amount="5000.00", payment_terms_days=30)
    url = f"{INVOICES}/{draft['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(
        url, json={"notes": "x"}, headers=if_match(ws.headers(), draft["version"] + 5)
    )
    assert stale.status_code == 412
    changed = ok(
        await client.patch(
            url,
            json={"amount": "6000.50", "issue_date": "2026-12-05", "buyer_reference": "PO-9"},
            headers=if_match(ws.headers(), draft["version"]),
        )
    )
    assert changed["total_amount"] == "6000.5000"
    assert changed["outstanding_amount"] == "6000.5000"
    assert changed["issue_date"] == "2026-12-05"
    assert changed["due_date"] == "2027-01-04"  # terms follow the issue date
    assert changed["buyer_reference"] == "PO-9"
    over = await client.patch(
        url, json={"amount": "999999.00"}, headers=if_match(ws.headers(), changed["version"])
    )
    assert over.status_code == 409
    assert over.json()["details"]["code"] == "over_invoiced"
    precision = await client.patch(
        url, json={"amount": "10.001"}, headers=if_match(ws.headers(), changed["version"])
    )
    assert precision.status_code == 422
    unchanged = ok(
        await client.patch(
            url, json={"notes": None}, headers=if_match(ws.headers(), changed["version"])
        )
    )
    assert unchanged["version"] == changed["version"]  # nothing changed, nothing bumped
    audit = await rows(
        ws,
        "SELECT summary FROM audit_log WHERE subject_id = :id AND action = 'update'",
        id=draft["id"],
    )
    assert any("changed" in a[0] for a in audit)


async def test_due_date_before_issue_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    r = await client.patch(
        f"{INVOICES}/{draft['id']}",
        json={"due_date": "2020-01-01"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 422


async def test_finalize_with_a_new_issue_date_moves_a_terms_due_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws, payment_terms_days=45)
    issued = await finalize(client, ws, draft, {"issue_date": "2026-12-10"})
    assert (issued["issue_date"], issued["due_date"]) == ("2026-12-10", "2027-01-24")


async def test_two_drafts_cannot_over_invoice_the_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)  # USD 12,450.00
    await invoice(client, ws, so["id"], draft=True, amount="12000.00")
    r = await client.post(
        INVOICES,
        json={"sales_order_id": so["id"], "draft": True, "amount": "500.00"},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "over_invoiced"


# ---------------------------------------------------------------- cancel


async def test_cancel_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    url = f"{INVOICES}/{inv['id']}/transitions"
    no_reason = await client.post(
        url, json={"to": "cancelled"}, headers=if_match(ws.headers(), inv["version"])
    )
    assert no_reason.status_code == 422
    p = await payment(client, ws, "100.00")
    await allocate(client, ws, p["id"], inv["id"], "100.00")
    inv = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    blocked = await client.post(
        url,
        json={"to": "cancelled", "reason": "Wrong buyer"},
        headers=if_match(ws.headers(), inv["version"]),
    )
    assert blocked.status_code == 409
    assert blocked.json()["details"]["code"] == "invoice_has_allocations"

    other = await invoice(client, ws, so["id"], amount="500.00")
    await note(client, ws, other["id"], "credit", "50.00")
    other = await get(client, f"{INVOICES}/{other['id']}", ws.headers())
    blocked = await client.post(
        f"{INVOICES}/{other['id']}/transitions",
        json={"to": "cancelled", "reason": "Duplicate"},
        headers=if_match(ws.headers(), other["version"]),
    )
    assert blocked.json()["details"]["code"] == "invoice_has_notes"

    third = await invoice(client, ws, so["id"], amount="100.00")
    assert await _timers(ws, third["id"]) >= 1
    cancelled = ok(
        await client.post(
            f"{INVOICES}/{third['id']}/transitions",
            json={"to": "cancelled", "reason": "Duplicate"},
            headers=if_match(ws.headers(), third["version"]),
        )
    )
    assert (cancelled["status"], cancelled["cancel_reason"]) == ("cancelled", "Duplicate")
    assert await _timers(ws, third["id"]) == 0
    again = await client.post(
        f"{INVOICES}/{third['id']}/transitions",
        json={"to": "cancelled", "reason": "Again"},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    assert again.json()["details"]["code"] == "invoice_cancelled"
    bad = await client.post(
        f"{INVOICES}/{third['id']}/transitions",
        json={"to": "paid", "reason": "x"},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    assert bad.status_code == 422


# ---------------------------------------------------------------- notes


async def test_credit_note_reduces_what_is_owed_exactly(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    credit = await note(
        client, ws, inv["id"], "credit", "100.10", tax_amount="15.27", reason="Quality claim"
    )
    assert credit["ref"].startswith("CN/26-27/")
    assert (credit["status"], credit["amount"], credit["tax_amount"]) == (
        "issued",
        "100.1000",
        "15.2700",
    )
    after = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert after["credited_amount"] == "100.1000"
    assert after["adjusted_total"] == "899.9000"
    assert after["outstanding_amount"] == "899.9000"
    assert after["total_amount"] == "1000.0000"  # the invoice itself never changes
    assert [n["ref"] for n in after["adjustments"]] == [credit["ref"]]
    too_much = await note(client, ws, inv["id"], "credit", "899.91", code=409)
    assert too_much["details"]["code"] == "credit_exceeds_outstanding"
    rest = await note(client, ws, inv["id"], "credit", "899.90")
    credited = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (credited["status"], credited["outstanding_amount"]) == ("credited", "0.0000")
    assert await _timers(ws, inv["id"]) == 0
    # Cancelling a note reopens the invoice and brings its reminders back.
    r = await client.patch(
        f"{INVOICES}/{inv['id']}/notes/{rest['id']}",
        json={"status": "cancelled", "cancel_reason": "Issued in error"},
        headers=if_match(ws.headers(), rest["version"]),
    )
    cancelled = ok(r)
    assert (cancelled["status"], cancelled["cancel_reason"]) == ("cancelled", "Issued in error")
    reopened = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (reopened["status"], reopened["outstanding_amount"]) == ("open", "899.9000")
    assert await _timers(ws, inv["id"]) >= 1
    again = await client.patch(
        f"{INVOICES}/{inv['id']}/notes/{rest['id']}",
        json={"reason": "x"},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    assert again.json()["details"]["code"] == "note_cancelled"


async def test_debit_note_reopens_a_paid_invoice(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    p = await payment(client, ws, "1000.00")
    await allocate(client, ws, p["id"], inv["id"], "1000.00")
    paid = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (paid["status"], paid["settled_on"]) == ("paid", "2026-12-01")
    debit = await note(client, ws, inv["id"], "debit", "12.50", reason="Extra freight")
    assert debit["ref"].startswith("DN/26-27/")
    after = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (after["status"], after["outstanding_amount"], after["settled_on"]) == (
        "partially_paid",
        "12.5000",
        None,
    )
    # A paid invoice can't take a credit note: that would be a refund.
    assert (await note(client, ws, inv["id"], "debit", "0.01"))["status"] == "issued"
    # Changing the debit note's amount moves the invoice by the difference only.
    changed = ok(
        await client.patch(
            f"{INVOICES}/{inv['id']}/notes/{debit['id']}",
            json={"amount": "2.50", "reason": "Freight agreed lower"},
            headers=if_match(ws.headers(), debit["version"]),
        )
    )
    assert (changed["amount"], changed["reason"]) == ("2.5000", "Freight agreed lower")
    after = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert (after["debited_amount"], after["outstanding_amount"]) == ("2.5100", "2.5100")


async def test_debit_note_cannot_drop_below_what_was_received(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    debit = await note(client, ws, inv["id"], "debit", "100.00")
    p = await payment(client, ws, "1100.00")
    await allocate(client, ws, p["id"], inv["id"], "1100.00")
    r = await client.patch(
        f"{INVOICES}/{inv['id']}/notes/{debit['id']}",
        json={"status": "cancelled", "cancel_reason": "Not agreed"},
        headers=if_match(ws.headers(), debit["version"]),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "note_reduces_below_settled"


async def test_note_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    on_draft = await note(client, ws, draft["id"], "credit", "1.00", code=409)
    assert on_draft["details"]["code"] == "invoice_is_draft"
    inv = await finalize(client, ws, draft)
    precision = await note(client, ws, inv["id"], "credit", "1.001", code=422)
    assert precision["details"]["code"] == "amount_precision"
    credit = await note(client, ws, inv["id"], "credit", "10.00", tax_amount="1.00")
    url = f"{INVOICES}/{inv['id']}/notes/{credit['id']}"
    assert (await client.patch(url, json={"reason": "y"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(
        url, json={"reason": "y"}, headers=if_match(ws.headers(), credit["version"] + 1)
    )
    assert stale.status_code == 412
    tax = await client.patch(
        url, json={"amount": "0.50"}, headers=if_match(ws.headers(), credit["version"])
    )
    assert tax.status_code == 422
    assert tax.json()["details"]["code"] == "note_tax_exceeds_amount"
    missing = await client.patch(
        f"{INVOICES}/{inv['id']}/notes/{draft['id']}",
        json={"reason": "y"},
        headers=if_match(ws.headers(), 1),
    )
    assert missing.status_code == 404


async def test_note_creation_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    body = {"kind": "credit", "amount": "25.00", "reason": "Discount"}
    headers = {**ws.headers(), "Idempotency-Key": "note-key-0001"}
    first = ok(await client.post(f"{INVOICES}/{inv['id']}/notes", json=body, headers=headers), 201)
    second = ok(await client.post(f"{INVOICES}/{inv['id']}/notes", json=body, headers=headers), 201)
    assert first["id"] == second["id"]
    count = await scalar(
        ws, "SELECT count(*) FROM invoice_notes WHERE invoice_id = :id", id=inv["id"]
    )
    assert count == 1
    after = await get(client, f"{INVOICES}/{inv['id']}", ws.headers())
    assert after["credited_amount"] == "25.0000"


async def test_list_notes_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    made = [await note(client, ws, inv["id"], "debit", f"{n}.00") for n in (1, 2, 3)]
    page = await get(client, f"{INVOICES}/{inv['id']}/notes?limit=2", ws.headers())
    assert [n["id"] for n in page["items"]] == [m["id"] for m in made[:2]]
    rest = await get(
        client, f"{INVOICES}/{inv['id']}/notes?cursor={page['next_cursor']}", ws.headers()
    )
    assert [n["id"] for n in rest["items"]] == [made[2]["id"]]
    missing = await client.get(f"{INVOICES}/{so['id']}/notes", headers=ws.headers())
    assert missing.status_code == 404


async def test_note_on_a_shipment_invoice_tells_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"], amount="1000.00")
    await note(client, ws, inv["id"], "credit", "1000.00")
    detail = await get(client, f"{API_SHIP}/{ship['id']}", ws.headers())
    # Fully credited counts as settled for the money track.
    assert detail["tracks"]["money"]["state"] == "paid"


API_SHIP = "/api/v1/shipments"


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_only_finance_changes_invoices(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    draft = await _draft(client, ws)
    headers = await ws.add_member(role)
    v = if_match(headers, draft["version"])
    for method, url, body in (
        ("PATCH", f"{INVOICES}/{draft['id']}", {"notes": "x"}),
        ("POST", f"{INVOICES}/{draft['id']}/finalize", {}),
        ("POST", f"{INVOICES}/{draft['id']}/transitions", {"to": "cancelled", "reason": "x"}),
        (
            "POST",
            f"{INVOICES}/{draft['id']}/notes",
            {"kind": "credit", "amount": "1", "reason": "x"},
        ),
        ("GET", f"{INVOICES}/{draft['id']}/notes", None),
    ):
        r = await client.request(method, url, json=body, headers=v)
        assert r.status_code == 403, (method, url)


async def test_finance_member_can_and_admin_reads_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    assert (await finalize(client, ws, draft, headers=finance))["status"] == "open"
    admin = await ws.add_member(Role.ADMIN)
    assert (await client.get(f"{INVOICES}/{draft['id']}/notes", headers=admin)).status_code == 200
    r = await client.post(
        f"{INVOICES}/{draft['id']}/notes",
        json={"kind": "credit", "amount": "1", "reason": "x"},
        headers=admin,
    )
    assert r.status_code == 403


async def test_other_workspace_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    for method, url, body in (
        ("PATCH", f"{INVOICES}/{draft['id']}", {"notes": "x"}),
        ("POST", f"{INVOICES}/{draft['id']}/finalize", {}),
        ("GET", f"{INVOICES}/{draft['id']}/notes", None),
        (
            "POST",
            f"{INVOICES}/{draft['id']}/notes",
            {"kind": "debit", "amount": "1", "reason": "x"},
        ),
    ):
        r = await client.request(
            method, url, json=body, headers=if_match(other_ws.headers(), draft["version"])
        )
        assert r.status_code == 404, (method, url)
    assert await post(
        client, INVOICES, {"sales_order_id": draft["sales_order_id"]}, other_ws.headers(), 404
    )
