"""Presentations received under an import LC through the API (#350, ADR 0397 §9): recorded with a
decision-deadline reminder, accepted (clean, or through the never-automatic
`accept_lc_discrepancies` approval) or refused, made payable through a drafted payment out, paid
and reverted by that payment's own events; utilisation, permissions and tenant isolation.
Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import default_registry
from tests.integration.buying.support import Masters, import_po, masters, ok, po_line, problem
from tests.integration.conftest import Workspace
from tests.integration.lc.test_import_lc_api import APPROVALS, EXPIRY, approve, from_po, submit
from tests.integration.records.conftest import ctx_for
from tests.integration.rules.helpers import create_lc

LCS = "/api/v1/letters-of-credit"
ITEMS = "/api/v1/lc-presentations-received"
OUTGOING = "/api/v1/outgoing-payments"
DUE = "2027-02-15"  # a Monday


def at(day: date, zone: str) -> datetime:
    """09:00 on `day` in the workspace's time zone, as UTC."""
    return datetime.combine(day, time(9, 0), tzinfo=ZoneInfo(zone)).astimezone(UTC)


def match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


def on_lc(lc_id: str) -> str:
    return f"{LCS}/{lc_id}/presentations-received"


async def issued_lc(
    client: httpx.AsyncClient, ws: Workspace, m: Masters | None = None
) -> dict[str, Any]:
    """An import LC for USD 48,000 (19,200 kg at 2.50) the bank has issued."""
    m = m or await masters(client, ws)
    po = await import_po(client, ws, m, [po_line(m.sorbitol, "19200", "2.5000")])
    lc = ok(
        await client.post(from_po(po["id"]), json={"expiry_date": EXPIRY}, headers=ws.headers()),
        201,
    )
    submitted = await submit(client, ws, lc, ws.headers())
    ok(await approve(client, ws, submitted["approval_id"]))
    number = f"SYN-ILC-{uuid.uuid4().hex[:8].upper()}"
    patched = ok(
        await client.patch(
            f"{LCS}/{lc['id']}",
            json={"lc_number": number, "issue_date": "2026-12-04"},
            headers=match(ws.headers(), 2),
        )
    )
    issued = ok(
        await client.post(
            f"{LCS}/{lc['id']}/transitions",
            json={"to": "issued"},
            headers=match(ws.headers(), patched["version"]),
        )
    )
    assert (issued["status"], issued["amount"][:5]) == ("issued", "48000")
    return dict(issued)


def body(**kw: Any) -> dict[str, Any]:
    return {
        "reference": f"IMPBILL-{uuid.uuid4().hex[:6].upper()}",
        "notified_on": "2027-02-10",
        "amount": "48000.00",
        "currency": "USD",
        "documents": [
            {"type": "bill_of_lading", "count": 3},
            {"type": "commercial_invoice", "count": 2},
        ],
        "discrepancies": [
            {"code": None, "description": "Late shipment"},
            {"code": None, "description": "Invoice description differs"},
        ],
        **kw,
    }


async def record(
    client: httpx.AsyncClient,
    ws: Workspace,
    lc: dict[str, Any],
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    return dict(
        ok(
            await client.post(on_lc(lc["id"]), json=body(**kw), headers=headers or ws.headers()),
            201,
        )
    )


async def act(
    client: httpx.AsyncClient,
    ws: Workspace,
    p: dict[str, Any],
    action: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{ITEMS}/{p['id']}/{action}",
        json=payload,
        headers=match(headers or ws.headers(), p["version"]),
    )


async def get(client: httpx.AsyncClient, ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    return dict(ok(await client.get(f"{ITEMS}/{p['id']}", headers=ws.headers())))


async def utilisation(
    client: httpx.AsyncClient, ws: Workspace, lc: dict[str, Any]
) -> tuple[Decimal, Decimal]:
    u = ok(await client.get(f"{LCS}/{lc['id']}/utilisation", headers=ws.headers()))
    return Decimal(u["drawn_amount"]), Decimal(u["settled_amount"])


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def events(ws: Workspace, subject_id: str) -> list[str]:
    rows = await sql(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :i ORDER BY created_at, id",
        i=uuid.UUID(subject_id),
    )
    return [str(r[0]) for r in rows]


# ---------------------------------------------------------------- AC1


async def test_ac1_record_and_deadline_task(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await issued_lc(client, ws)
    key = f"pres-{uuid.uuid4().hex[:8]}"
    h = {**ws.headers(), "Idempotency-Key": key}
    payload = body(decision_due_on=DUE)
    r = await client.post(on_lc(lc["id"]), json=payload, headers=h)
    p = ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert (p["status"], p["discrepant"], p["version"]) == ("received", True, 1)
    assert (Decimal(p["amount"]), p["currency"], p["lc_number"]) == (
        Decimal("48000"),
        "USD",
        lc["lc_number"],
    )
    assert [d["description"] for d in p["discrepancies"]] == [
        "Late shipment",
        "Invoice description differs",
    ]
    assert p["documents"][0] == {"type": "bill_of_lading", "count": 3}
    # Idempotent replay: the same row.
    again = ok(await client.post(on_lc(lc["id"]), json=payload, headers=h), 201)
    assert again["id"] == p["id"]
    listed = ok(await client.get(on_lc(lc["id"]), headers=ws.headers()))
    assert [x["id"] for x in listed] == [p["id"]]
    # Audited, with an event that carries no amount.
    audit = ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "lc_presentation_received", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert any(p["reference"] in str(a.get("summary")) for a in audit["items"])
    assert await events(ws, p["id"]) == ["lc_presentation_received.created"]
    [(payload_json,)] = await sql(
        ws, "SELECT payload FROM domain_events WHERE subject_id = :i", i=uuid.UUID(p["id"])
    )
    assert "amount" not in payload_json
    assert "48000" not in str(payload_json)

    # One timer, one business day before the bank's date, 09:00 workspace time.
    [(zone, country)] = await sql(
        ws, "SELECT timezone, country FROM tenants WHERE id = :t", t=ws.tenant_id
    )
    timers = await sql(
        ws,
        "SELECT kind, status, due_at FROM timers WHERE subject_id = :i",
        i=uuid.UUID(p["id"]),
    )
    assert country == "IN"  # the LC's entity is in India; 12 and 16 Feb 2027 are working days
    # Monday 15 Feb -> Friday 12 Feb, 09:00 workspace time.
    expected = at(date(2027, 2, 12), zone)
    assert [(t[0], t[1], t[2]) for t in timers] == [
        ("lc_presentation_received.decision_due", "pending", expected)
    ]

    # PATCH moves the same timer.
    moved = ok(
        await client.patch(
            f"{ITEMS}/{p['id']}",
            json={"decision_due_on": "2027-02-17"},
            headers=match(ws.headers(), 1),
        )
    )
    assert (moved["decision_due_on"], moved["version"]) == ("2027-02-17", 2)
    timers = await sql(
        ws, "SELECT status, due_at FROM timers WHERE subject_id = :i", i=uuid.UUID(p["id"])
    )
    # Wednesday 17 Feb -> Tuesday 16 Feb.
    assert [(t[0], t[1]) for t in timers] == [("pending", at(date(2027, 2, 16), zone))]
    assert "lc_presentation_received.updated" in await events(ws, p["id"])

    # Fired (twice): one task on the LC for the LC's creator, and `task.created`.
    dispatcher = TimerDispatchService(ws.sessions, default_registry())
    fire_at = datetime(2027, 2, 18, tzinfo=UTC)
    report = await dispatcher.fire_due(ctx_for(ws), now=fire_at)
    assert report.fired >= 1
    await sql(
        ws,
        "UPDATE timers SET status = 'pending' WHERE subject_id = :i",
        i=uuid.UUID(p["id"]),
    )
    await dispatcher.fire_due(ctx_for(ws), now=fire_at)  # redelivered: still one task
    tasks = ok(
        await client.get(
            "/api/v1/tasks",
            params={"subject_type": "letter_of_credit", "subject_id": lc["id"]},
            headers=ws.headers(),
        )
    )
    assert len(tasks["items"]) == 1
    task = tasks["items"][0]
    assert p["reference"] in task["title"]
    assert "2027-02-17" in task["title"]
    assert task["assignee_user_id"] == str(ws.owner_id)
    created = await sql(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'task.created' AND subject_id = :i",
        i=uuid.UUID(task["id"]),
    )
    assert created == [(1,)]
    assert (await events(ws, p["id"]))[-1] == "lc_presentation_received.decision_due"

    # Re-dated after the reminder fired: the timer fires again and a second task is created.
    redated = ok(
        await client.patch(
            f"{ITEMS}/{p['id']}",
            json={"decision_due_on": "2027-02-19"},
            headers=match(ws.headers(), moved["version"]),
        )
    )
    timers = await sql(
        ws, "SELECT status, due_at FROM timers WHERE subject_id = :i", i=uuid.UUID(p["id"])
    )
    assert [(t[0], t[1]) for t in timers] == [("pending", at(date(2027, 2, 18), zone))]
    await dispatcher.fire_due(ctx_for(ws), now=datetime(2027, 2, 20, tzinfo=UTC))
    tasks = ok(
        await client.get(
            "/api/v1/tasks",
            params={"subject_type": "letter_of_credit", "subject_id": lc["id"]},
            headers=ws.headers(),
        )
    )
    assert len(tasks["items"]) == 2
    assert any("2027-02-19" in t["title"] for t in tasks["items"])

    # Cleared, then set again: the reminder comes back with the new due time, whether it had
    # fired (re-armed) or was cancelled by the clearing (revived).
    version = redated["version"]
    for day, reminder, after_clear in (
        ("2027-02-24", date(2027, 2, 23), "fired"),
        ("2027-02-26", date(2027, 2, 25), "cancelled"),
    ):
        cleared = ok(
            await client.patch(
                f"{ITEMS}/{p['id']}",
                json={"decision_due_on": None},
                headers=match(ws.headers(), version),
            )
        )
        timers = await sql(
            ws, "SELECT status FROM timers WHERE subject_id = :i", i=uuid.UUID(p["id"])
        )
        assert timers == [(after_clear,)]
        reset = ok(
            await client.patch(
                f"{ITEMS}/{p['id']}",
                json={"decision_due_on": day},
                headers=match(ws.headers(), cleared["version"]),
            )
        )
        version = reset["version"]
        timers = await sql(
            ws, "SELECT status, due_at FROM timers WHERE subject_id = :i", i=uuid.UUID(p["id"])
        )
        assert [(t[0], t[1]) for t in timers] == [("pending", at(reminder, zone))]

    # Without a deadline there is no timer.
    plain = await record(client, ws, lc)
    assert (
        await sql(ws, "SELECT id FROM timers WHERE subject_id = :i", i=uuid.UUID(plain["id"])) == []
    )


# ---------------------------------------------------------------- AC2


async def test_ac2_accept_with_approval_and_utilisation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc, decision_due_on=DUE)
    r = await act(client, ws, p, "decide", {"decision": "accept"})
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["status"] == "under_review"
    assert r.headers["etag"] == 'W/"2"'
    approval = ok(await client.get(f"{APPROVALS}/{out['approval_id']}", headers=ws.headers()))
    assert (approval["status"], approval["action_type"]) == ("pending", "accept_lc_discrepancies")
    assert approval["route_reason"] == "never_automatic"
    waiting = await get(client, ws, p)
    assert (waiting["status"], waiting["approval_id"], waiting["version"]) == (
        "under_review",
        out["approval_id"],
        2,
    )
    assert await utilisation(client, ws, lc) == (Decimal(0), Decimal(0))
    # Never automatic: always a person's call (the CHECKs say so too, test_migration_0614).
    assert (approval["route"], approval["decided_by_policy"]) == ("require_approval", False)
    assert approval["money"] == {"amount": p["amount"], "currency": "USD"}
    assert (approval["subject_type"], approval["subject_id"]) == (
        "lc_presentation_received",
        p["id"],
    )
    # Waiting for approval: no new decision, no edit.
    problem(
        await act(client, ws, waiting, "decide", {"decision": "accept"}),
        409,
        "presentation_not_decidable",
    )

    ok(await approve(client, ws, out["approval_id"]))
    accepted = await get(client, ws, p)
    assert (accepted["status"], accepted["version"]) == ("accepted", 3)
    assert accepted["decided_at"] is not None
    assert await utilisation(client, ws, lc) == (Decimal("48000"), Decimal(0))
    # The deadline reminder is off once decided.
    timers = await sql(ws, "SELECT status FROM timers WHERE subject_id = :i", i=uuid.UUID(p["id"]))
    assert timers == [("cancelled",)]

    # A clean presentation is accepted at once: 200, no approval.
    clean = await record(client, ws, lc, discrepancies=[], amount="1000.00")
    assert clean["discrepant"] is False
    r = await act(
        client, ws, clean, "decide", {"decision": "accept", "reason": "Bank confirmed the drawing"}
    )
    done = ok(r)
    assert (done["status"], done["approval_id"]) == ("accepted", None)
    assert r.headers["etag"] == 'W/"2"'
    assert await utilisation(client, ws, lc) == (Decimal("49000"), Decimal(0))

    # Changed (version) after it was sent for approval: the applier refuses.
    changed = await record(client, ws, lc, amount="500.00")
    r = await act(
        client,
        ws,
        changed,
        "decide",
        {"decision": "accept", "reason": "Bank confirmed the drawing"},
    )
    assert r.status_code == 202
    approval_id = r.json()["approval_id"]
    await sql(
        ws,
        "UPDATE lc_presentations_received SET version = version + 1 WHERE id = :i",
        i=uuid.UUID(changed["id"]),
    )
    problem(await approve(client, ws, approval_id), 409, "presentation_changed")
    assert (await get(client, ws, changed))["status"] == "under_review"
    pending = ok(await client.get(f"{APPROVALS}/{approval_id}", headers=ws.headers()))
    assert pending["status"] == "pending"


async def test_ac2_rejected_approval_returns_to_received(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc)
    r = await act(client, ws, p, "decide", {"decision": "accept"})
    approval_id = r.json()["approval_id"]
    rejected = ok(
        await client.post(
            f"{APPROVALS}/{approval_id}/reject",
            json={"reason": "Supplier must fix the invoice"},
            headers=ws.headers(),
        )
    )
    assert rejected["status"] == "rejected"
    back = await get(client, ws, p)
    assert (back["status"], back["approval_id"], back["version"]) == ("received", None, 3)
    assert await utilisation(client, ws, lc) == (Decimal(0), Decimal(0))
    # It can be decided again: a new approval.
    r = await act(client, ws, back, "decide", {"decision": "accept"})
    assert r.status_code == 202
    assert r.json()["approval_id"] != approval_id


# ---------------------------------------------------------------- AC3


async def test_ac3_refuse_reason_and_locks(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc)
    problem(await act(client, ws, p, "decide", {"decision": "refuse"}), 422, "reason_required")
    problem(
        await act(client, ws, p, "decide", {"decision": "refuse", "reason": "   "}),
        422,
        "reason_required",
    )
    # A stale ETag is 412.
    r = await client.post(
        f"{ITEMS}/{p['id']}/decide",
        json={"decision": "refuse", "reason": "x"},
        headers=match(ws.headers(), 9),
    )
    assert r.status_code == 412
    refused = ok(
        await act(client, ws, p, "decide", {"decision": "refuse", "reason": "Late shipment"})
    )
    assert (refused["status"], refused["decision_reason"]) == ("refused", "Late shipment")
    assert await utilisation(client, ws, lc) == (Decimal(0), Decimal(0))
    # Not `received` any more: no decision, no edit (status before version: an old ETag too).
    problem(
        await act(client, ws, p, "decide", {"decision": "accept"}),
        409,
        "presentation_not_decidable",
    )
    r = await client.patch(
        f"{ITEMS}/{p['id']}", json={"amount": "1.00"}, headers=match(ws.headers(), 1)
    )
    problem(r, 409, "presentation_locked")
    # Cancel: a reason, from refused (or received); not once accepted.
    problem(await act(client, ws, refused, "cancel", {}), 422, "reason_required")
    cancelled = ok(await act(client, ws, refused, "cancel", {"reason": "Entered twice"}))
    # The refusal's reason stays; the cancel reason is in the audit trail.
    assert (cancelled["status"], cancelled["decision_reason"]) == ("cancelled", "Late shipment")
    # The cancelled one frees its reference.
    again = await record(client, ws, lc, reference=p["reference"])
    assert again["reference"] == p["reference"]
    fresh = ok(await act(client, ws, again, "cancel", {"reason": "Wrong LC"}))
    assert fresh["status"] == "cancelled"
    clean = await record(client, ws, lc, discrepancies=[])
    accepted = ok(await act(client, ws, clean, "decide", {"decision": "accept"}))
    problem(
        await act(client, ws, accepted, "cancel", {"reason": "x"}),
        409,
        "presentation_not_cancellable",
    )
    problem(
        await client.patch(
            f"{ITEMS}/{clean['id']}",
            json={"reference": "X"},
            headers=match(ws.headers(), accepted["version"]),
        ),
        409,
        "presentation_locked",
    )
    # PATCH in `received` changes only what is sent, and checks the currency.
    open_ = await record(client, ws, lc)
    problem(
        await client.patch(
            f"{ITEMS}/{open_['id']}", json={"currency": "EUR"}, headers=match(ws.headers(), 1)
        ),
        422,
        "presentation_currency_mismatch",
    )
    patched = ok(
        await client.patch(
            f"{ITEMS}/{open_['id']}",
            json={"discrepancies": []},
            headers=match(ws.headers(), 1),
        )
    )
    assert (patched["discrepant"], patched["reference"], patched["version"]) == (
        False,
        open_["reference"],
        2,
    )


# ---------------------------------------------------------------- AC4


async def _accepted(client: httpx.AsyncClient, ws: Workspace, lc: dict[str, Any]) -> dict[str, Any]:
    p = await record(client, ws, lc, discrepancies=[])
    return dict(ok(await act(client, ws, p, "decide", {"decision": "accept"})))


async def test_ac4_payable_and_paid(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await issued_lc(client, ws)
    received = await record(client, ws, lc)
    problem(
        await act(client, ws, received, "payable", {"due_date": "2027-05-11"}),
        409,
        "presentation_not_payable",
    )
    p = await _accepted(client, ws, lc)
    problem(await act(client, ws, p, "payable", {}), 422, "due_date_required")
    payable = ok(await act(client, ws, p, "payable", {"due_date": "2027-05-11"}))
    assert (payable["status"], payable["due_date"]) == ("payable", "2027-05-11")
    assert payable["outgoing_payment_id"]
    assert payable["outgoing_payment_ref"].startswith("OP/")
    payment = ok(
        await client.get(f"{OUTGOING}/{payable['outgoing_payment_id']}", headers=ws.headers())
    )
    assert (payment["status"], Decimal(payment["amount"]), payment["currency"]) == (
        "drafted",
        Decimal("48000"),
        "USD",
    )
    assert (payment["payee_party_id"], payment["payment_date"], payment["bill_reference"]) == (
        lc["beneficiary_party_id"],
        "2027-05-11",
        p["reference"],
    )
    assert payment["purchase_order_id"] == lc["purchase_order_id"]
    drafted = await sql(
        ws,
        "SELECT count(*) FROM outgoing_payments WHERE bill_reference = :r",
        r=p["reference"],
    )
    assert drafted == [(1,)]
    # Recorded through the payment's own transition: the presentation is paid.
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "recorded"},
            headers=match(ws.headers(), payment["version"]),
        )
    )
    paid = await get(client, ws, p)
    assert (paid["status"], paid["outgoing_payment_id"]) == ("paid", payment["id"])
    assert await utilisation(client, ws, lc) == (Decimal("48000"), Decimal("48000"))
    assert (await events(ws, p["id"]))[-2:] == [
        "lc_presentation_received.payable",
        "lc_presentation_received.paid",
    ]

    # An LC without a supplier: nothing to pay.
    other = await issued_lc(client, ws)
    q = await _accepted(client, ws, other)
    await sql(
        ws,
        "UPDATE letters_of_credit SET beneficiary_party_id = NULL WHERE id = :i",
        i=uuid.UUID(other["id"]),
    )
    problem(
        await act(client, ws, q, "payable", {"due_date": "2027-05-11"}), 422, "supplier_required"
    )
    assert (await get(client, ws, q))["status"] == "accepted"
    # The payment's own rules apply unchanged: a member who can't see costs is refused and
    # nothing is written.
    third = await issued_lc(client, ws)
    r3 = await _accepted(client, ws, third)
    ops_admin = await ws.add_member(Role.ADMIN)
    r = await act(client, ws, r3, "payable", {"due_date": "2027-05-11"}, headers=ops_admin)
    assert r.status_code == 403  # no finance:write at the route


async def test_ac4_cancelled_payment_reverts(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await issued_lc(client, ws)
    p = await _accepted(client, ws, lc)
    payable = ok(await act(client, ws, p, "payable", {"due_date": "2027-05-11"}))
    payment = ok(
        await client.get(f"{OUTGOING}/{payable['outgoing_payment_id']}", headers=ws.headers())
    )
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "cancelled", "reason": "Wrong date"},
            headers=match(ws.headers(), payment["version"]),
        )
    )
    back = await get(client, ws, p)
    assert (back["status"], back["outgoing_payment_id"], back["due_date"]) == (
        "accepted",
        None,
        None,
    )
    assert (await events(ws, p["id"]))[-1] == "lc_presentation_received.reverted"
    assert await utilisation(client, ws, lc) == (Decimal("48000"), Decimal(0))
    # A new payable can be set; recording then cancelling a paid one reverts too.
    again = ok(await act(client, ws, back, "payable", {"due_date": "2027-05-20"}))
    assert again["outgoing_payment_id"] not in {None, payment["id"]}
    second = ok(
        await client.get(f"{OUTGOING}/{again['outgoing_payment_id']}", headers=ws.headers())
    )
    recorded = ok(
        await client.post(
            f"{OUTGOING}/{second['id']}/transitions",
            json={"to": "recorded"},
            headers=match(ws.headers(), second["version"]),
        )
    )
    assert (await get(client, ws, p))["status"] == "paid"
    ok(
        await client.post(
            f"{OUTGOING}/{second['id']}/transitions",
            json={"to": "cancelled", "reason": "Bounced"},
            headers=match(ws.headers(), recorded["version"]),
        )
    )
    assert (await get(client, ws, p))["status"] == "accepted"
    assert await utilisation(client, ws, lc) == (Decimal("48000"), Decimal(0))


# ---------------------------------------------------------------- AC5


async def test_ac5_wrong_lc(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await masters(client, ws)
    # A beneficiary (export) LC.
    export = await create_lc(client, ws)
    problem(
        await client.post(on_lc(export["id"]), json=body(), headers=ws.headers()),
        409,
        "lc_not_applicant_or_not_open",
    )
    # An application (draft), then applied.
    po = await import_po(client, ws, m)
    draft = ok(
        await client.post(from_po(po["id"]), json={"expiry_date": EXPIRY}, headers=ws.headers()),
        201,
    )
    problem(
        await client.post(on_lc(draft["id"]), json=body(), headers=ws.headers()),
        409,
        "lc_not_applicant_or_not_open",
    )
    submitted = await submit(client, ws, draft, ws.headers())
    ok(await approve(client, ws, submitted["approval_id"]))
    problem(
        await client.post(on_lc(draft["id"]), json=body(), headers=ws.headers()),
        409,
        "lc_not_applicant_or_not_open",
    )
    # Closed, cancelled, expired.
    lc = await issued_lc(client, ws, m)
    for status in ("closed", "cancelled", "expired"):
        await sql(
            ws,
            "UPDATE letters_of_credit SET status = :s, status_reason = 'synthetic' WHERE id = :i",
            s=status,
            i=uuid.UUID(lc["id"]),
        )
        problem(
            await client.post(on_lc(lc["id"]), json=body(), headers=ws.headers()),
            409,
            "lc_not_applicant_or_not_open",
        )
    for status in ("amendment_requested", "utilized", "issued"):
        await sql(
            ws,
            "UPDATE letters_of_credit SET status = :s WHERE id = :i",
            s=status,
            i=uuid.UUID(lc["id"]),
        )
        await record(client, ws, lc)
    # Currency and reference.
    problem(
        await client.post(on_lc(lc["id"]), json=body(currency="EUR"), headers=ws.headers()),
        422,
        "presentation_currency_mismatch",
    )
    first = await record(client, ws, lc)
    problem(
        await client.post(
            on_lc(lc["id"]), json=body(reference=first["reference"]), headers=ws.headers()
        ),
        409,
        "presentation_reference_taken",
    )
    # Another LC may use the same bank reference.
    other = await issued_lc(client, ws, m)
    await record(client, ws, other, reference=first["reference"])
    # An unknown LC is 404; a non-positive amount is 422.
    assert (
        await client.post(on_lc(str(uuid.uuid4())), json=body(), headers=ws.headers())
    ).status_code == 404
    assert (
        await client.post(on_lc(lc["id"]), json=body(amount="0"), headers=ws.headers())
    ).status_code == 422


# ---------------------------------------------------------------- AC6 / AC7


async def test_ac7_isolation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    p = await record(client, ws, lc, headers=finance)
    # Tenant B sees nothing of tenant A's.
    other = other_ws.headers()
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=other)).status_code == 404
    assert (await client.get(on_lc(lc["id"]), headers=other)).status_code == 404
    assert (await client.post(on_lc(lc["id"]), json=body(), headers=other)).status_code == 404
    assert (
        await client.patch(f"{ITEMS}/{p['id']}", json={"amount": "1"}, headers=match(other, 1))
    ).status_code == 404
    for action, payload in (
        ("decide", {"decision": "accept"}),
        ("payable", {"due_date": "2027-05-11"}),
        ("cancel", {"reason": "x"}),
    ):
        r = await client.post(f"{ITEMS}/{p['id']}/{action}", json=payload, headers=match(other, 1))
        assert r.status_code == 404, (action, r.text)
    # Without finance:read, no read; without finance:write, no write.
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=ops)).status_code == 403
    assert (await client.get(on_lc(lc["id"]), headers=ops)).status_code == 403
    admin = await ws.add_member(Role.ADMIN)  # finance:read, not finance:write
    assert (await client.get(f"{ITEMS}/{p['id']}", headers=admin)).status_code == 200
    assert (await client.get(on_lc(lc["id"]), headers=admin)).status_code == 200
    for headers in (ops, admin):
        assert (await client.post(on_lc(lc["id"]), json=body(), headers=headers)).status_code == 403
        assert (
            await client.patch(
                f"{ITEMS}/{p['id']}", json={"amount": "1"}, headers=match(headers, 1)
            )
        ).status_code == 403
        for action, payload in (
            ("decide", {"decision": "refuse", "reason": "x"}),
            ("payable", {"due_date": "2027-05-11"}),
            ("cancel", {"reason": "x"}),
        ):
            r = await client.post(
                f"{ITEMS}/{p['id']}/{action}", json=payload, headers=match(headers, 1)
            )
            assert r.status_code == 403, (action, r.text)
    # The finance member works it end to end; an unknown presentation is 404.
    assert (await client.get(f"{ITEMS}/{uuid.uuid4()}", headers=finance)).status_code == 404
    done = ok(
        await client.post(
            f"{ITEMS}/{p['id']}/decide",
            json={"decision": "refuse", "reason": "Late shipment"},
            headers=match(finance, 1),
        )
    )
    assert done["status"] == "refused"


# ---------------------------------------------------------------- review fixes


async def test_ac4_edited_payment_is_not_paid(client: httpx.AsyncClient, ws: Workspace) -> None:
    """A drafted payment edited before it is recorded doesn't settle the presentation."""
    lc = await issued_lc(client, ws)
    p = await _accepted(client, ws, lc)
    payable = ok(await act(client, ws, p, "payable", {"due_date": "2027-05-11"}))
    payment = ok(
        await client.get(f"{OUTGOING}/{payable['outgoing_payment_id']}", headers=ws.headers())
    )
    edited = ok(
        await client.patch(
            f"{OUTGOING}/{payment['id']}",
            json={"amount": "47000.00"},
            headers=match(ws.headers(), payment["version"]),
        )
    )
    ok(
        await client.post(
            f"{OUTGOING}/{payment['id']}/transitions",
            json={"to": "recorded"},
            headers=match(ws.headers(), edited["version"]),
        )
    )
    still = await get(client, ws, p)
    assert (still["status"], still["outgoing_payment_id"]) == ("payable", payment["id"])
    assert (await events(ws, p["id"]))[-1] == "lc_presentation_received.payment_mismatch"
    assert await utilisation(client, ws, lc) == (Decimal("48000"), Decimal(0))
    audit = ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "lc_presentation_received", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert any("doesn't match" in str(a.get("summary")) for a in audit["items"])


async def test_cancel_under_review_closes_the_approval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await issued_lc(client, ws)
    p = await record(client, ws, lc)
    r = await act(client, ws, p, "decide", {"decision": "accept"})
    approval_id = r.json()["approval_id"]
    waiting = await get(client, ws, p)
    cancelled = ok(await act(client, ws, waiting, "cancel", {"reason": "Bank withdrew notice"}))
    assert (cancelled["status"], cancelled["decision_reason"]) == (
        "cancelled",
        "Bank withdrew notice",
    )
    approval = ok(await client.get(f"{APPROVALS}/{approval_id}", headers=ws.headers()))
    assert approval["status"] == "rejected"
    assert await utilisation(client, ws, lc) == (Decimal(0), Decimal(0))

    # A rejection that arrives after the presentation moved on changes nothing but is noted.
    q = await record(client, ws, lc)
    r = await act(client, ws, q, "decide", {"decision": "accept"})
    stale = r.json()["approval_id"]
    await sql(
        ws,
        "UPDATE lc_presentations_received SET status = 'received', approval_id = NULL"
        " WHERE id = :i",
        i=uuid.UUID(q["id"]),
    )
    rejected = ok(
        await client.post(
            f"{APPROVALS}/{stale}/reject", json={"reason": "Too late"}, headers=ws.headers()
        )
    )
    assert rejected["status"] == "rejected"
    after = await get(client, ws, q)
    assert (after["status"], after["version"]) == ("received", 2)
    audit = ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "lc_presentation_received", "subject_id": q["id"]},
            headers=ws.headers(),
        )
    )
    assert any("moved on" in str(a.get("summary")) for a in audit["items"])
