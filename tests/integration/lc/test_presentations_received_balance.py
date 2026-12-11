"""#635: an import LC presentation's available balance (accepting more needs a reason), and the
payment hook across legal entities. Synthetic data only."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import Role
from tests.integration.buying.support import ok, problem
from tests.integration.conftest import Workspace
from tests.integration.lc.test_import_lc_api import APPROVALS
from tests.integration.lc.test_presentations_received_api import (
    ITEMS,
    OUTGOING,
    _accepted,
    act,
    events,
    get,
    issued_lc,
    match,
    on_lc,
    record,
    sql,
)
from tests.integration.payments.test_shipment_costs_api import counting

API = "/api/v1"
REASON = "Bank confirmed the drawing within the amended amount"


def money(value: Any) -> Decimal | None:
    return None if value is None else Decimal(value)


async def audit_lines(client: httpx.AsyncClient, ws: Workspace, p: dict[str, Any]) -> list[str]:
    out = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "lc_presentation_received", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    return [str(a.get("summary")) for a in out["items"]]


async def last_payload(ws: Workspace, p: dict[str, Any], type_: str) -> dict[str, Any]:
    rows = await sql(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :i AND type = :t"
        " ORDER BY created_at DESC, id DESC LIMIT 1",
        i=uuid.UUID(p["id"]),
        t=type_,
    )
    return dict(rows[0][0])


async def approvals_for(ws: Workspace, p: dict[str, Any]) -> int:
    [(n,)] = await sql(
        ws, "SELECT count(*) FROM approvals WHERE subject_id = :i", i=uuid.UUID(p["id"])
    )
    return int(n)


# ---------------------------------------------------------------- AC1


async def test_ac1_available_balance_on_reads(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    lc = await issued_lc(client, ws)
    accepted = await _accepted(client, ws, lc)  # 48,000 drawn: nothing left
    assert (accepted["available_balance"], accepted["exceeds_available"]) == (None, False)
    await sql(
        ws,
        "UPDATE letters_of_credit SET tolerance_plus_pct = 50 WHERE id = :i",
        i=uuid.UUID(lc["id"]),
    )
    # Maximum 72,000; 48,000 drawn.
    paid = await record(client, ws, lc, discrepancies=[], amount="1000.00")
    paid = ok(await act(client, ws, paid, "decide", {"decision": "accept"}))
    paid = ok(await act(client, ws, paid, "payable", {"due_date": "2027-05-11"}))
    payment = ok(
        await client.get(f"{OUTGOING}/{paid['outgoing_payment_id']}", headers=ws.headers())
    )
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "recorded"},
            headers=match(ws.headers(), payment["version"]),
        )
    )
    payable = await record(client, ws, lc, discrepancies=[], amount="1000.00")
    payable = ok(await act(client, ws, payable, "decide", {"decision": "accept"}))
    payable = ok(await act(client, ws, payable, "payable", {"due_date": "2027-05-11"}))
    refused = await record(client, ws, lc, amount="1000.00")
    refused = ok(await act(client, ws, refused, "decide", {"decision": "refuse", "reason": "x"}))
    cancelled = await record(client, ws, lc, amount="1000.00")
    cancelled = ok(await act(client, ws, cancelled, "cancel", {"reason": "Entered twice"}))
    # 50,000 drawn. Under review: 5,000 (pending for the others).
    review = await record(client, ws, lc, amount="5000.00")
    assert (await act(client, ws, review, "decide", {"decision": "accept"})).status_code == 202
    received = await record(client, ws, lc, amount="20000.00")

    got = {p["id"]: await get(client, ws, p) for p in (review, received)}
    assert (got[received["id"]]["status"], money(got[received["id"]]["available_balance"])) == (
        "received",
        Decimal("17000"),
    )
    assert got[received["id"]]["available_balance"] == "17000.0000"
    assert got[received["id"]]["exceeds_available"] is True
    # Its own amount is never in its own pending.
    assert (got[review["id"]]["status"], money(got[review["id"]]["available_balance"])) == (
        "under_review",
        Decimal("22000"),
    )
    assert got[review["id"]]["exceeds_available"] is False
    paid_now = await get(client, ws, paid)
    assert paid_now["status"] == "paid"
    for p in (accepted, paid_now, payable, refused, cancelled):
        now = await get(client, ws, p)
        assert (now["available_balance"], now["exceeds_available"]) == (None, False), now["status"]

    # The list carries the same values as get.
    listed = {x["id"]: x for x in ok(await client.get(on_lc(lc["id"]), headers=ws.headers()))}
    assert len(listed) == 7
    for pid, one in got.items():
        assert (listed[pid]["available_balance"], listed[pid]["exceeds_available"]) == (
            one["available_balance"],
            one["exceeds_available"],
        )

    # A constant number of queries, however many presentations the page has.
    async def measure() -> int:
        with counting(api_engine) as statements:
            ok(await client.get(on_lc(lc["id"]), headers=ws.headers()))
        return len(statements)

    few = await measure()
    for _ in range(4):
        await record(client, ws, lc, amount="100.00")
    more = await record(client, ws, lc, amount="100.00")
    assert (await act(client, ws, more, "decide", {"decision": "accept"})).status_code == 202
    assert await measure() == few


# ---------------------------------------------------------------- AC2


async def test_ac2_clean_over_balance_needs_a_reason(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    # Exactly the available balance fits (strict >): accepted with no reason.
    first = await record(client, ws, lc, discrepancies=[])
    assert (first["available_balance"], first["exceeds_available"]) == ("48000.0000", False)
    ok(await act(client, ws, first, "decide", {"decision": "accept"}))
    p = await record(client, ws, lc, discrepancies=[], amount="1000.00")
    assert (p["available_balance"], p["exceeds_available"]) == ("0.0000", True)
    before_events = await events(ws, p["id"])
    before_audit = await audit_lines(client, ws, p)
    for payload in ({"decision": "accept"}, {"decision": "accept", "reason": "   "}):
        body = problem(
            await act(client, ws, p, "decide", payload), 422, "presentation_exceeds_available"
        )
        assert body["details"] == {
            "code": "presentation_exceeds_available",
            "currency": "USD",
            "amount": "1000.0000",
            "available": "0.0000",
        }
        assert "USD 1000.0000" in body["detail"]
        assert "USD 0.0000" in body["detail"]
    # A stale ETag still gets 412 first.
    r = await client.post(
        f"{ITEMS}/{p['id']}/decide", json={"decision": "accept"}, headers=match(ws.headers(), 9)
    )
    assert r.status_code == 412
    same = await get(client, ws, p)
    assert (same["status"], same["version"], same["decision_reason"]) == ("received", 1, None)
    assert await events(ws, p["id"]) == before_events
    assert await audit_lines(client, ws, p) == before_audit

    r = await act(client, ws, p, "decide", {"decision": "accept", "reason": f"  {REASON} "})
    done = ok(r)
    assert (done["status"], done["decision_reason"], done["approval_id"]) == (
        "accepted",
        REASON,
        None,
    )
    assert (done["available_balance"], done["exceeds_available"]) == (None, False)
    lines = await audit_lines(client, ws, p)
    assert any("above the LC's available balance" in s and REASON in s for s in lines)
    decided = await last_payload(ws, p, "lc_presentation_received.decided")
    assert decided["exceeds_available"] is True
    assert "amount" not in decided  # never amounts in events

    # Not exceeding: as before, a reason is ignored and no flag is set.
    other = await issued_lc(client, ws)
    q = await record(client, ws, other, discrepancies=[], amount="100.00")
    fine = ok(await act(client, ws, q, "decide", {"decision": "accept", "reason": "ignored"}))
    assert (fine["status"], fine["decision_reason"]) == ("accepted", None)
    assert "exceeds_available" not in await last_payload(ws, q, "lc_presentation_received.decided")


# ---------------------------------------------------------------- AC3


async def test_ac3_discrepant_over_balance_goes_to_approval_with_the_reason(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc, amount="49000.00")
    assert (p["available_balance"], p["exceeds_available"]) == ("48000.0000", True)
    problem(
        await act(client, ws, p, "decide", {"decision": "accept"}),
        422,
        "presentation_exceeds_available",
    )
    assert await approvals_for(ws, p) == 0
    assert (await get(client, ws, p))["version"] == 1

    r = await act(client, ws, p, "decide", {"decision": "accept", "reason": REASON})
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["status"] == "under_review"
    approval = ok(await client.get(f"{APPROVALS}/{out['approval_id']}", headers=ws.headers()))
    assert approval["payload"]["exceeds_available"] is True
    assert approval["payload"]["override_reason"] == REASON
    assert approval["payload"]["amount"] == "49000.0000"
    text = approval["reasoning"]["reasoning"]
    assert "USD 1000.0000 more than the LC still has available" in text
    assert f"Reason given: {REASON}." in text
    waiting = await get(client, ws, p)
    assert (waiting["status"], waiting["decision_reason"]) == ("under_review", REASON)
    decided = await last_payload(ws, p, "lc_presentation_received.decided")
    assert decided["exceeds_available"] is True
    lines = await audit_lines(client, ws, p)
    assert any("sent for approval, above the LC's available balance" in s for s in lines)

    # Rejected: back to received, and the override doesn't carry over.
    ok(
        await client.post(
            f"{APPROVALS}/{out['approval_id']}/reject",
            json={"reason": "Ask the bank for an amendment"},
            headers=ws.headers(),
        )
    )
    back = await get(client, ws, p)
    assert (back["status"], back["decision_reason"], back["approval_id"]) == (
        "received",
        None,
        None,
    )
    problem(
        await act(client, ws, back, "decide", {"decision": "accept"}),
        422,
        "presentation_exceeds_available",
    )


# ---------------------------------------------------------------- AC4


async def test_ac4_pending_approvals_and_tolerance_count(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    a = await record(client, ws, lc, amount="30000.00")
    assert (await act(client, ws, a, "decide", {"decision": "accept"})).status_code == 202
    b = await record(client, ws, lc, discrepancies=[], amount="20000.00")
    assert (b["available_balance"], b["exceeds_available"]) == ("18000.0000", True)
    body = problem(
        await act(client, ws, b, "decide", {"decision": "accept"}),
        422,
        "presentation_exceeds_available",
    )
    assert (body["details"]["amount"], body["details"]["available"]) == (
        "20000.0000",
        "18000.0000",
    )
    # A's own amount isn't pending for itself.
    assert (await get(client, ws, a))["available_balance"] == "48000.0000"

    # Tolerance: +10 % on 48,000 is 52,800.
    tol = await issued_lc(client, ws)
    await sql(
        ws,
        "UPDATE letters_of_credit SET tolerance_plus_pct = 10 WHERE id = :i",
        i=uuid.UUID(tol["id"]),
    )
    c = await record(client, ws, tol, discrepancies=[], amount="52000.00")
    assert (c["available_balance"], c["exceeds_available"]) == ("52800.0000", False)
    done = ok(await act(client, ws, c, "decide", {"decision": "accept"}))
    assert (done["status"], done["decision_reason"]) == ("accepted", None)

    # Opening drawn amounts reduce it.
    opened = await issued_lc(client, ws)
    await sql(
        ws,
        "UPDATE letters_of_credit SET opening_drawn_amount = 40000 WHERE id = :i",
        i=uuid.UUID(opened["id"]),
    )
    d = await record(client, ws, opened, discrepancies=[], amount="9000.00")
    assert (d["available_balance"], d["exceeds_available"]) == ("8000.0000", True)
    problem(
        await act(client, ws, d, "decide", {"decision": "accept"}),
        422,
        "presentation_exceeds_available",
    )
    await sql(
        ws,
        "UPDATE letters_of_credit SET opening_drawn_amount = 48000 WHERE id = :i",
        i=uuid.UUID(opened["id"]),
    )
    assert (await get(client, ws, d))["available_balance"] == "0.0000"


# ---------------------------------------------------------------- AC5


async def _payable_in_other_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """A payable presentation of an LC (without a purchase order) in entity B, set payable by a
    caller working in the default entity: the drafted payment is in B (#962). Plus a finance
    member limited to B."""
    lc = await issued_lc(client, ws)
    p = await _accepted(client, ws, lc)
    entity_b = ok(
        await client.post(
            f"{API}/entities",
            json={
                "code": f"B{uuid.uuid4().hex[:4].upper()}",
                "legal_name": f"Synthetic Imports B {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=ws.headers(),
        ),
        201,
    )["id"]
    # #962: the LC has no purchase order, so nothing but the LC says which entity the payment
    # belongs to. The LC and the presentation are in entity B, the caller works in the default
    # entity: the payment must land in B (it used to land in the caller's entity).
    await sql(
        ws,
        "UPDATE letters_of_credit SET purchase_order_id = NULL WHERE id = :i",
        i=uuid.UUID(lc["id"]),
    )
    for table, key in (("letters_of_credit", lc["id"]), ("lc_presentations_received", p["id"])):
        await sql(
            ws,
            f"UPDATE {table} SET entity_id = :e WHERE id = :i",
            e=uuid.UUID(entity_b),
            i=uuid.UUID(key),
        )
    payable = ok(await act(client, ws, p, "payable", {"due_date": "2027-05-11"}))
    [(pay_entity, pay_po)] = await sql(
        ws,
        "SELECT entity_id, purchase_order_id FROM outgoing_payments WHERE id = :i",
        i=uuid.UUID(payable["outgoing_payment_id"]),
    )
    assert (str(pay_entity), pay_po) == (entity_b, None)
    member = await ws.add_member(Role.FINANCE)
    me = ok(await client.get(f"{API}/me", headers=member))
    rows = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    row = next(m for m in rows if m["user_id"] == me["user_id"])
    ok(
        await client.put(
            f"{API}/workspace/members/{row['membership_id']}/entities",
            json={"entity_ids": [entity_b]},
            headers=ws.headers(),
        )
    )
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=member)).status_code == 200
    return (
        payable,
        ok(await client.get(f"{OUTGOING}/{payable['outgoing_payment_id']}", headers=member)),
        member,
    )


async def test_ac5_payment_recorded_by_another_entitys_member_pays_the_presentation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p, payment, member = await _payable_in_other_entity(client, ws)
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "recorded"},
            headers=match(member, payment["version"]),
        )
    )
    paid = await get(client, ws, p)
    assert (paid["status"], paid["outgoing_payment_id"]) == ("paid", payment["id"])
    assert "lc_presentation_received.paid" in await events(ws, p["id"])
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=member)).status_code == 200


async def test_ac5_payment_cancelled_by_another_entitys_member_reverts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p, payment, member = await _payable_in_other_entity(client, ws)
    recorded = ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "recorded"},
            headers=match(member, payment["version"]),
        )
    )
    assert (await get(client, ws, p))["status"] == "paid"
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "cancelled", "reason": "Bounced"},
            headers=match(member, recorded["version"]),
        )
    )
    back = await get(client, ws, p)
    assert (back["status"], back["outgoing_payment_id"], back["due_date"]) == (
        "accepted",
        None,
        None,
    )
    assert (await events(ws, p["id"]))[-1] == "lc_presentation_received.reverted"
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=member)).status_code == 200


# ---------------------------------------------------------------- AC6


async def test_ac6_permission_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc, discrepancies=[], amount="49000.00")
    payload = {"decision": "accept", "reason": REASON}
    for role in (Role.VIEWER, Role.OPERATIONS):
        headers = await ws.add_member(role)
        r = await client.post(f"{ITEMS}/{p['id']}/decide", json=payload, headers=match(headers, 1))
        assert r.status_code == 403, (role, r.text)
    r = await client.post(
        f"{ITEMS}/{p['id']}/decide", json=payload, headers=match(other_ws.headers(), 1)
    )
    assert r.status_code == 404, r.text
    same = await get(client, ws, p)
    assert (same["status"], same["version"], same["decision_reason"]) == ("received", 1, None)
