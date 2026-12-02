"""Supplier bills through the API (ADR 0141): 2-way and 3-way matching with tolerances, charges and
stated totals, approval with and without a reason, reopen and cancel, duplicates, archive,
re-matching when receipts change, cost visibility (403 `costs_hidden`), permissions, If-Match,
idempotency, settings and tenant isolation."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.buying.support import (
    BILLS,
    GRN,
    NOW,
    PO,
    SETTINGS,
    TODAY,
    Masters,
    if_match,
    import_po,
    masters,
    ok,
    po_line,
    post,
    problem,
    receipt_line,
    receive,
)
from tests.integration.conftest import Workspace


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Masters:
    return await masters(client, ws)


def bill_body(
    po: dict[str, Any], qty: str = "400", price: str = "2.5000", **kw: Any
) -> dict[str, Any]:
    return {
        "purchase_order_id": po["id"],
        "supplier_bill_number": kw.pop("number", f"INV-{uuid.uuid4().hex[:6]}"),
        "bill_date": TODAY.isoformat(),
        "lines": kw.pop(
            "lines",
            [
                {
                    "purchase_order_line_id": po["lines"][0]["id"],
                    "quantity": qty,
                    "unit_price": price,
                }
            ],
        ),
        **kw,
    }


async def bill(
    client: httpx.AsyncClient, ws: Workspace, po: dict[str, Any], **kw: Any
) -> dict[str, Any]:
    return dict(await post(client, BILLS, bill_body(po, **kw), ws.headers()))


async def received_po(
    client: httpx.AsyncClient, ws: Workspace, m: Masters, accepted: str = "400"
) -> dict[str, Any]:
    po = await import_po(client, ws, m)
    await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], accepted)])
    return po


async def settings(client: httpx.AsyncClient, ws: Workspace, **changes: Any) -> dict[str, Any]:
    current = ok(await client.get(SETTINGS, headers=ws.headers()))
    body = {**{k: v for k, v in current.items() if k != "version"}, **changes}
    return dict(ok(await client.put(SETTINGS, json=body, headers=ws.headers())))


def codes(b: dict[str, Any]) -> set[tuple[str, str]]:
    every = [i for ln in b["lines"] for i in ln["issues"]] + b["issues"]
    return {(i["code"], i["severity"]) for i in every}


async def move(
    client: httpx.AsyncClient, ws: Workspace, b: dict[str, Any], to: str, reason: str | None = None
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if reason is not None:
        body["reason"] = reason
    return await client.post(f"{BILLS}/{b['id']}/transitions", json=body, headers=ws.headers())


# ---------------------------------------------------------------- matching


async def test_three_way_match_then_a_second_bill_is_flagged(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    first = await bill(client, ws, po, due_date="2027-01-31")
    assert first["ref"].startswith("VB/")
    assert (first["status"], first["match_type"], first["match_status"]) == (
        "draft",
        "three_way",
        "matched",
    )
    assert (first["subtotal_amount"], first["total_amount"], first["outstanding_amount"]) == (
        "1000.0000",
        "1000.0000",
        "1000.0000",
    )
    assert (first["currency"], first["minor_units"]) == ("USD", 2)
    [ln] = first["lines"]
    assert (ln["po_quantity"], ln["po_unit"], ln["expected_amount"]) == (
        "400.0000",
        "KGM",
        "1000.0000",
    )
    approved = ok(await move(client, ws, first, "approved"))
    assert approved["status"] == "approved"
    assert approved["approved_at"] is not None
    assert approved["approval_note"] is None

    second = await bill(client, ws, po, qty="300")
    assert second["match_status"] == "mismatch"
    assert codes(second) == {("qty_over_received", "mismatch")}
    issue = second["lines"][0]["issues"][0]
    assert issue["label"] == "Billed more than was accepted"
    assert issue["detail"] == {"billed": "700", "unit": "KGM", "accepted": "400"}
    body = problem(await move(client, ws, second, "approved"), 409, "bill_mismatch")
    assert body["details"]["issues"] == ["qty_over_received"]
    forced = ok(await move(client, ws, second, "approved", "Balance arrives next week; agreed"))
    assert (forced["status"], forced["approval_note"]) == (
        "approved",
        "Balance arrives next week; agreed",
    )


@pytest.mark.parametrize(
    ("price", "status"),
    [("2.5500", "within_tolerance"), ("2.5501", "mismatch"), ("2.4000", "matched")],
)
async def test_price_tolerance(
    client: httpx.AsyncClient, ws: Workspace, m: Masters, price: str, status: str
) -> None:
    await settings(client, ws, price_tolerance_pct="2")
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po, price=price)
    assert made["match_status"] == status


async def test_quantity_tolerance(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    await settings(client, ws, quantity_tolerance_pct="5")
    po = await received_po(client, ws, m)
    assert (await bill(client, ws, po, qty="420"))["match_status"] == "within_tolerance"
    assert (await bill(client, ws, po, qty="1"))["match_status"] == "mismatch"


async def test_two_way_ignores_receipts(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    two = await bill(client, ws, po, qty="1000", match_type="two_way")
    assert two["match_status"] == "matched"
    three = await bill(client, ws, po, qty="10")
    assert ("not_received", "mismatch") in codes(three)
    assert ("qty_over_ordered", "mismatch") in codes(three)


async def test_default_match_type_comes_from_the_settings(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    await settings(client, ws, default_match_type="two_way")
    po = await import_po(client, ws, m)
    assert (await bill(client, ws, po))["match_type"] == "two_way"


async def test_charges_and_the_stated_total(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(
        client,
        ws,
        po,
        freight_amount="120.00",
        tax_amount="18.00",
        stated_total_amount="1100.00",
    )
    assert made["total_amount"] == "1138.0000"
    assert codes(made) == {("charges_over", "mismatch"), ("stated_total_differs", "mismatch")}
    assert {i["code"] for i in made["issues"]} == {"charges_over", "stated_total_differs"}


async def test_a_unit_that_doesnt_convert_is_flagged_not_refused(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(
        client,
        ws,
        po,
        lines=[
            {
                "purchase_order_line_id": po["lines"][0]["id"],
                "quantity": "16",
                "unit": "C62",
                "unit_price": "62.5000",
            }
        ],
    )
    assert codes(made) == {("unit_not_convertible", "mismatch")}
    assert made["lines"][0]["po_quantity"] is None
    bags = await bill(
        client,
        ws,
        po,
        lines=[
            {
                "purchase_order_line_id": po["lines"][0]["id"],
                "quantity": "16",
                "unit": "XBG",
                "unit_price": "62.5000",
            }
        ],
    )
    assert bags["match_status"] == "matched"
    assert bags["lines"][0]["po_quantity"] == "400.0000"


# ---------------------------------------------------------------- input rules


async def test_bill_input_rules(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await received_po(client, ws, m)
    problem(
        await client.post(BILLS, json=bill_body(po, currency="EUR"), headers=ws.headers()),
        422,
        "currency_mismatch",
    )
    problem(
        await client.post(BILLS, json=bill_body(po, freight_amount="10.001"), headers=ws.headers()),
        422,
        "too_precise",
    )
    other = await import_po(client, ws, m)
    wrong_line = bill_body(
        po,
        lines=[
            {
                "purchase_order_line_id": other["lines"][0]["id"],
                "quantity": "1",
                "unit_price": "1",
            }
        ],
    )
    problem(
        await client.post(BILLS, json=wrong_line, headers=ws.headers()), 422, "bill_line_not_found"
    )
    early_due = bill_body(po, due_date="2026-01-01")
    assert (await client.post(BILLS, json=early_due, headers=ws.headers())).status_code == 422
    draft = await import_po(client, ws, m, issue=False)
    problem(
        await client.post(BILLS, json=bill_body(draft), headers=ws.headers()),
        409,
        "po_not_billable",
    )
    problem(
        await client.post(
            BILLS,
            json={**bill_body(po), "purchase_order_id": str(uuid.uuid4())},
            headers=ws.headers(),
        ),
        422,
        "po_not_found",
    )


async def test_a_suppliers_bill_number_is_recorded_once(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    first = await bill(client, ws, po, number="NB/2026/0042")
    body = problem(
        await client.post(BILLS, json=bill_body(po, number="nb/2026/ 0042"), headers=ws.headers()),
        409,
        "duplicate_bill",
    )
    assert body["details"]["ref"] == first["ref"]
    ok(await move(client, ws, first, "cancelled", "Entered twice"))
    again = await bill(client, ws, po, number="NB/2026/0042")
    assert again["status"] == "draft"


# ---------------------------------------------------------------- lifecycle


async def test_edit_a_draft_rematches_and_needs_if_match(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po, qty="500")
    assert made["match_status"] == "mismatch"
    url = f"{BILLS}/{made['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json={"notes": "x"}, headers=if_match(ws.headers(), 42))
    ).status_code == 412
    fixed = ok(
        await client.patch(
            url,
            json={
                "lines": [
                    {
                        "purchase_order_line_id": po["lines"][0]["id"],
                        "quantity": "400",
                        "unit_price": "2.5000",
                    }
                ],
                "due_date": "2027-02-15",
            },
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert (fixed["match_status"], fixed["total_amount"], fixed["due_date"]) == (
        "matched",
        "1000.0000",
        "2027-02-15",
    )
    assert fixed["version"] == made["version"] + 1
    approved = ok(await move(client, ws, fixed, "approved"))
    problem(
        await client.patch(
            url, json={"notes": "late"}, headers=if_match(ws.headers(), approved["version"])
        ),
        409,
        "bill_not_draft",
    )
    problem(await move(client, ws, approved, "draft"), 422, "reason_required")
    reopened = ok(await move(client, ws, approved, "draft", "Supplier sent a corrected bill"))
    assert (reopened["status"], reopened["approved_at"], reopened["status_reason"]) == (
        "draft",
        None,
        "Supplier sent a corrected bill",
    )
    history = ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "vendor_bill", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert {e["action"] for e in history["items"]} >= {"create", "update", "approve"}


async def test_cancel_needs_a_reason_and_blocks_the_po_cancel_until_then(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await bill(client, ws, po, match_type="two_way")
    r = await client.post(
        f"{PO}/{po['id']}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers=ws.headers(),
    )
    problem(r, 409, "po_has_bills")
    problem(await move(client, ws, made, "cancelled"), 422, "reason_required")
    cancelled = ok(await move(client, ws, made, "cancelled", "Wrong supplier"))
    assert (cancelled["status"], cancelled["status_reason"]) == ("cancelled", "Wrong supplier")
    problem(await move(client, ws, cancelled, "approved"), 409, "bill_cancelled")
    problem(
        await client.post(f"{BILLS}/{made['id']}/match", headers=ws.headers()),
        409,
        "bill_cancelled",
    )
    ok(
        await client.post(
            f"{PO}/{po['id']}/transitions",
            json={"to": "cancelled", "reason": "Supplier failed"},
            headers=ws.headers(),
        )
    )


async def test_illegal_transitions(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po)
    problem(await move(client, ws, made, "draft", "x"), 409, "illegal_transition")
    approved = ok(await move(client, ws, made, "approved"))
    problem(await move(client, ws, approved, "approved"), 409, "illegal_transition")
    stale = await client.post(
        f"{BILLS}/{made['id']}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers=if_match(ws.headers(), 1),
    )
    assert stale.status_code == 412


async def test_archive_a_draft(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po)
    url = f"{BILLS}/{made['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    r = await client.delete(url, headers=if_match(ws.headers(), made["version"]))
    assert r.status_code == 204, r.text
    assert ok(await client.get(BILLS, headers=ws.headers()))["items"] == []
    shown = ok(await client.get(BILLS, params={"include_archived": True}, headers=ws.headers()))
    assert [b["id"] for b in shown["items"]] == [made["id"]]
    finance = await ws.add_member(Role.FINANCE)
    r = await client.get(BILLS, params={"include_archived": True}, headers=finance)
    assert r.status_code == 403
    got = ok(await client.get(url, headers=ws.headers()))
    assert got["archived_at"] is not None
    problem(
        await client.delete(url, headers=if_match(ws.headers(), got["version"])),
        409,
        "subject_archived",
    )
    # Its number is free again.
    await bill(client, ws, po, number=made["supplier_bill_number"])
    other = await bill(client, ws, po, qty="0.5")
    approved = ok(await move(client, ws, other, "approved", "ok"))
    problem(
        await client.delete(
            f"{BILLS}/{other['id']}", headers=if_match(ws.headers(), approved["version"])
        ),
        409,
        "not_a_draft",
    )


async def test_receipts_rematch_draft_bills(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await bill(client, ws, po)
    assert codes(made) == {("not_received", "mismatch")}
    receipt = await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "400")])
    assert ok(await client.get(f"{BILLS}/{made['id']}", headers=ws.headers()))["match_status"] == (
        "matched"
    )
    ok(
        await client.post(
            f"{GRN}/{receipt['id']}/reverse", json={"reason": "wrong PO"}, headers=ws.headers()
        )
    )
    assert ok(await client.get(f"{BILLS}/{made['id']}", headers=ws.headers()))["match_status"] == (
        "mismatch"
    )


async def test_an_approved_three_way_bill_holds_its_receipt(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    receipt = await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "400")])
    made = await bill(client, ws, po)
    ok(await move(client, ws, made, "approved"))
    r = await client.post(
        f"{GRN}/{receipt['id']}/reverse", json={"reason": "wrong PO"}, headers=ws.headers()
    )
    body = problem(r, 409, "receipt_billed")
    assert body["details"]["refs"] == [made["ref"]]


async def test_match_again_after_the_tolerances_change(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po, price="2.6000")
    assert made["match_status"] == "mismatch"
    await settings(client, ws, price_tolerance_pct="5")
    unchanged = ok(await client.get(f"{BILLS}/{made['id']}", headers=ws.headers()))
    assert unchanged["match_status"] == "mismatch"
    again = ok(await client.post(f"{BILLS}/{made['id']}/match", headers=ws.headers()))
    assert again["match_status"] == "within_tolerance"
    assert again["version"] == made["version"] + 1


# ---------------------------------------------------------------- visibility and access


async def test_bills_are_hidden_from_roles_that_cant_see_costs(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po)
    viewer = await ws.add_member(Role.VIEWER)
    problem(await client.get(BILLS, headers=viewer), 403, "costs_hidden")
    problem(await client.get(f"{BILLS}/{made['id']}", headers=viewer), 403, "costs_hidden")
    ops = await ws.add_member(Role.OPS)
    assert ok(await client.get(f"{BILLS}/{made['id']}", headers=ops))["id"] == made["id"]
    assert (await client.post(BILLS, json=bill_body(po), headers=ops)).status_code == 403
    r = await client.post(f"{BILLS}/{made['id']}/transitions", json={"to": "approved"}, headers=ops)
    assert r.status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    ok(
        await client.post(
            f"{BILLS}/{made['id']}/transitions", json={"to": "approved"}, headers=finance
        )
    )
    assert (await post(client, BILLS, bill_body(po, qty="1"), finance))["status"] == "draft"


async def test_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await received_po(client, ws, m)
    body = bill_body(po)
    headers = {**ws.headers(), "Idempotency-Key": "bill-once-1"}
    a = await post(client, BILLS, body, headers)
    b = await post(client, BILLS, body, headers)
    assert a["id"] == b["id"]
    assert len(ok(await client.get(BILLS, headers=ws.headers()))["items"]) == 1


async def test_lists_filter_and_page(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await received_po(client, ws, m)
    made = [await bill(client, ws, po, qty="100")]
    # Approved against today's facts: before the other bills of the order exist.
    ok(await move(client, ws, made[0], "approved"))
    made += [await bill(client, ws, po, qty=q) for q in ("100", "250")]
    page = ok(await client.get(BILLS, params={"limit": 2}, headers=ws.headers()))
    assert len(page["items"]) == 2
    rest = ok(
        await client.get(
            BILLS, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert len(rest["items"]) == 1
    approved = ok(await client.get(BILLS, params={"status": "approved"}, headers=ws.headers()))
    assert [b["id"] for b in approved["items"]] == [made[0]["id"]]
    flagged = ok(await client.get(BILLS, params={"match_status": "mismatch"}, headers=ws.headers()))
    assert {b["id"] for b in flagged["items"]} == {made[2]["id"]}
    by_number = ok(
        await client.get(BILLS, params={"q": made[1]["supplier_bill_number"]}, headers=ws.headers())
    )
    assert [b["id"] for b in by_number["items"]] == [made[1]["id"]]
    by_po = ok(
        await client.get(BILLS, params={"purchase_order_id": po["id"]}, headers=ws.headers())
    )
    assert len(by_po["items"]) == 3


async def test_another_workspace_sees_nothing(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Masters
) -> None:
    po = await received_po(client, ws, m)
    made = await bill(client, ws, po)
    assert (
        await client.get(f"{BILLS}/{made['id']}", headers=other_ws.headers())
    ).status_code == 404
    assert ok(await client.get(BILLS, headers=other_ws.headers()))["items"] == []
    problem(
        await client.post(BILLS, json=bill_body(po), headers=other_ws.headers()),
        422,
        "po_not_found",
    )


# ---------------------------------------------------------------- settings


async def test_settings(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(SETTINGS, headers=ws.headers())
    first = ok(r)
    assert first == {
        "quantity_tolerance_pct": "0.0000",
        "price_tolerance_pct": "0.0000",
        "amount_tolerance_pct": "0.0000",
        "over_receipt_pct": "0.0000",
        "default_match_type": "three_way",
        "expiry_alert_days": 30,
        "version": 1,
    }
    assert r.headers["ETag"] == 'W/"1"'
    body = {k: v for k, v in first.items() if k != "version"}
    ops = await ws.add_member(Role.OPS)
    assert ok(await client.get(SETTINGS, headers=ops))["version"] == 1
    assert (await client.put(SETTINGS, json=body, headers=ops)).status_code == 403
    assert (
        await client.put(
            SETTINGS, json={**body, "price_tolerance_pct": "101"}, headers=ws.headers()
        )
    ).status_code == 422
    stale = await client.put(SETTINGS, json=body, headers=if_match(ws.headers(), 7))
    assert stale.status_code == 412
    saved = ok(
        await client.put(
            SETTINGS,
            json={**body, "price_tolerance_pct": "1.5"},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert (saved["price_tolerance_pct"], saved["version"]) == ("1.5000", 2)
    history = ok(await client.get("/api/v1/audit", headers=ws.headers()))
    assert any(e["subject_type"] == "purchasing_settings" for e in history["items"])


async def test_po_line_without_a_price_cant_be_matched_on_price(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m, [po_line(m.sorbitol, price=None)], issue=False)
    ok(
        await client.post(
            f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
        )
    )
    await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "10")])
    made = await bill(client, ws, po, qty="10")
    assert codes(made) == {("no_price_on_order", "mismatch")}
