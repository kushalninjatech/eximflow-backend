"""Bank guarantees over HTTP (#284): an issued advance-payment guarantee for a sales order from
draft to active, reductions and claims, the deadline timers through the real dispatcher (30 and 7
days before expiry, the claim period's end, then expiry), the linked-record and transition
refusals, concurrency and idempotency, permissions, entity scope and tenant isolation.
Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.bank_guarantee import BankGuarantee, BankGuaranteeEvent
from app.models.notification import Notification
from app.models.outbox import Timer
from app.repositories.unit_of_work import UnitOfWork
from app.services.guarantee_timers import handle_deadline
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import bank, create_lc
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import (
    API,
    customer,
    if_match,
    ok,
    party,
    sales_order,
)

GUARANTEES = f"{API}/bank-guarantees"
# The ticket's example day.
NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def body(applicant: str, beneficiary: str, bank_id: str, **kw: Any) -> dict[str, Any]:
    return {
        "direction": "issued",
        "instrument": "guarantee",
        "purpose": "advance_payment",
        "rules": "urdg_758",
        "amount": "30000",
        "currency": "USD",
        "issue_date": "2026-12-05",
        "expiry_date": "2027-03-31",
        "claim_period_end": "2027-04-15",
        "applicant_id": applicant,
        "beneficiary_id": beneficiary,
        "issuing_bank_id": bank_id,
        **kw,
    }


class Parties:
    def __init__(self, applicant: str, beneficiary: str, bank_id: str) -> None:
        self.applicant, self.beneficiary, self.bank = applicant, beneficiary, bank_id

    def body(self, **kw: Any) -> dict[str, Any]:
        return body(self.applicant, self.beneficiary, self.bank, **kw)


async def parties(client: httpx.AsyncClient, ws: Workspace) -> Parties:
    return Parties(
        await party(client, ws, "Synthetic Exports", ["supplier"]),
        await customer(client, ws),
        await bank(client, ws, "Synthetic Guarantee Bank"),
    )


async def make(
    client: httpx.AsyncClient,
    ws: Workspace,
    p: Parties | None = None,
    *,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    p = p or await parties(client, ws)
    r = await client.post(GUARANTEES, json=p.body(**kw), headers=headers or ws.headers())
    return ok(r, code)


async def move(
    client: httpx.AsyncClient,
    ws: Workspace,
    g: dict[str, Any],
    to: str,
    *,
    reason: str | None = None,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    base = headers or ws.headers()
    payload: dict[str, Any] = {"to": to}
    if reason is not None:
        payload["reason"] = reason
    return await client.post(
        f"{GUARANTEES}/{g['id']}/transitions",
        json=payload,
        headers=if_match(base, version if version is not None else g["version"]),
    )


async def activate(client: httpx.AsyncClient, ws: Workspace, g: dict[str, Any]) -> dict[str, Any]:
    return ok(await move(client, ws, g, "active"))


async def event(
    client: httpx.AsyncClient,
    ws: Workspace,
    g: dict[str, Any],
    kind: str,
    on_date: str = "2026-12-05",
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    base = headers or ws.headers()
    return await client.post(
        f"{GUARANTEES}/{g['id']}/events",
        json={"kind": kind, "on_date": on_date, **kw},
        headers=if_match(base, version if version is not None else g["version"]),
    )


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def _get(client: httpx.AsyncClient, ws: Workspace, g: dict[str, Any]) -> dict[str, Any]:
    return ok(await client.get(f"{GUARANTEES}/{g['id']}", headers=ws.headers()))


async def _fire(ws: Workspace, at: datetime) -> int:
    with clock.frozen_at(at):
        return (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)).fired


async def _events(ws: Workspace, gid: str, type_: str | None = None) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(gid))
        if type_ is not None:
            stmt = stmt.where(DomainEvent.type == type_)
        return list((await s.execute(stmt.order_by(DomainEvent.created_at))).scalars().all())


async def _audit(ws: Workspace, gid: str) -> list[AuditLog]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_id == uuid.UUID(gid))
        return list((await s.execute(stmt.order_by(AuditLog.created_at))).scalars().all())


async def _timers(ws: Workspace, gid: str, status: str | None = None) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.subject_id == uuid.UUID(gid))
        if status is not None:
            stmt = stmt.where(Timer.status == status)
        return list((await s.execute(stmt.order_by(Timer.due_at))).scalars().all())


async def _notes(ws: Workspace, gid: str) -> list[Notification]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Notification).where(Notification.subject_id == uuid.UUID(gid))
        return list((await s.execute(stmt)).scalars().all())


def _job(timer: Timer, **payload: Any) -> TimerJob:
    return TimerJob(
        id=timer.id,
        kind=timer.kind,
        subject_type=timer.subject_type,
        subject_id=timer.subject_id,
        due_at=timer.due_at,
        payload={**timer.payload, **payload},
        dedupe_key=timer.dedupe_key,
    )


async def _deliver(ws: Workspace, job: TimerJob) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await handle_deadline(ctx(ws), UnitOfWork(s), job)


# ---------------------------------------------------------------- AC1


async def test_ac1_create_and_activate(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await parties(client, ws)
    so = await sales_order(client, ws, p.beneficiary)
    r = await client.post(
        GUARANTEES, json=p.body(sales_order_id=so["id"], our_ref="BG-001"), headers=ws.headers()
    )
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["status"] == "draft"
    assert made["current_amount"] == "30000.0000"
    assert made["amount"] == "30000.0000"
    assert made["days_to_expiry"] == 116
    assert made["applicant_name"].startswith("Synthetic Exports")
    assert made["beneficiary_name"].startswith("Rhein Chemie")
    assert made["issuing_bank_name"].startswith("Synthetic Guarantee Bank")
    assert made["linked"] == {"type": "sales_order", "id": so["id"], "ref": so["ref"]}
    assert (made["direction"], made["instrument"], made["purpose"]) == (
        "issued",
        "guarantee",
        "advance_payment",
    )
    assert made["rules"] == "urdg_758"
    assert made["events"] == []
    assert made["archived_at"] is None
    # A draft arms no timers.
    assert await _timers(ws, made["id"]) == []

    moved = await move(client, ws, made, "active")
    active = ok(moved)
    assert active["status"] == "active"
    assert moved.headers["ETag"] == 'W/"2"'
    assert active["days_to_expiry"] == 116
    assert active["linked"]["ref"] == so["ref"]
    assert (await _get(client, ws, made))["status"] == "active"
    assert len(await _timers(ws, made["id"], "pending")) == 4


async def test_ac1_audit_and_event_on_every_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws, amount="30000.50")
    active = await activate(client, ws, made)
    types = [e.type for e in await _events(ws, made["id"])]
    assert types == ["bank_guarantee.created", "bank_guarantee.activated"]
    assert all("30000" not in str(e.payload) for e in await _events(ws, made["id"]))
    entries = await _audit(ws, made["id"])
    assert len(entries) == 2
    assert "30,000.50" in (entries[0].summary or "")
    assert entries[1].changes["status"] == {"from": "draft", "to": "active"}
    assert active["version"] == 2


async def test_ac1_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await parties(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"bg-{uuid.uuid4().hex[:8]}"}
    first = ok(await client.post(GUARANTEES, json=p.body(), headers=headers), 201)
    second = ok(await client.post(GUARANTEES, json=p.body(), headers=headers), 201)
    assert first["id"] == second["id"]
    assert len(ok(await client.get(GUARANTEES, headers=ws.headers()))["items"]) == 1


async def test_ac1_received_standby_lc_linked_to_an_lc(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    p = await parties(client, ws)
    made = await make(
        client,
        ws,
        p,
        direction="received",
        instrument="standby_lc",
        purpose="payment",
        rules="isp98",
        lc_id=lc["id"],
    )
    assert made["linked"]["type"] == "lc"
    assert made["linked"]["ref"] == lc["lc_number"]
    assert (made["direction"], made["instrument"]) == ("received", "standby_lc")


async def test_ac1_patch_and_conflicts(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws)
    r = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"our_ref": "BG-77", "amount": "45000", "notes": "Commission 0.5% a quarter"},
        headers=if_match(ws.headers(), made["version"]),
    )
    patched = ok(r)
    assert (patched["our_ref"], patched["amount"], patched["version"]) == ("BG-77", "45000.0000", 2)
    assert patched["current_amount"] == "45000.0000"
    assert r.headers["ETag"] == 'W/"2"'
    # A stale ETag is 412; none is 428; nothing changed means nothing written.
    stale = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"notes": "x"},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert stale.status_code == 412
    assert (
        await client.patch(f"{GUARANTEES}/{made['id']}", json={"notes": "x"}, headers=ws.headers())
    ).status_code == 428
    same = ok(
        await client.patch(
            f"{GUARANTEES}/{made['id']}",
            json={"our_ref": "BG-77"},
            headers=if_match(ws.headers(), 2),
        )
    )
    assert same["version"] == 2
    # Required fields can't be cleared; unknown fields are refused.
    bad = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"expiry_date": None},
        headers=if_match(ws.headers(), 2),
    )
    assert bad.status_code == 422
    bad = await client.patch(
        f"{GUARANTEES}/{made['id']}", json={"colour": "red"}, headers=if_match(ws.headers(), 2)
    )
    assert bad.status_code == 422
    # Dates stay consistent after a patch.
    early = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"expiry_date": "2026-12-01"},
        headers=if_match(ws.headers(), 2),
    )
    assert (early.status_code, code(early)) == (422, "expiry_before_issue")


async def test_ac1_an_active_guarantee_locks_its_amount_but_moves_its_dates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    locked = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"amount": "1000"},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert (locked.status_code, code(locked)) == (422, "field_locked")
    moved = ok(
        await client.patch(
            f"{GUARANTEES}/{made['id']}",
            json={"claim_period_end": "2027-05-15", "bank_ref": "BANK-9"},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert moved["claim_period_end"] == "2027-05-15"
    # The timers follow the new date.
    on = sorted(t.payload["on"] for t in await _timers(ws, made["id"], "pending"))
    assert on == ["2027-03-01", "2027-03-24", "2027-05-15", "2027-05-16"]
    # The claim-end alert and the lapse moved; the other two timers stayed.
    assert len(await _timers(ws, made["id"], "cancelled")) == 2


async def test_ac1_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await parties(client, ws)
    so = await sales_order(client, ws, p.beneficiary)
    near = await activate(
        client, ws, await make(client, ws, p, expiry_date="2026-12-20", claim_period_end=None)
    )
    far = await activate(client, ws, await make(client, ws, p, sales_order_id=so["id"]))
    recv = await make(client, ws, p, direction="received", purpose="bid")
    everything = ok(await client.get(GUARANTEES, headers=ws.headers()))
    assert [i["id"] for i in everything["items"]] == [recv["id"], far["id"], near["id"]]
    assert everything["next_cursor"] is None

    def ids(items: dict[str, Any]) -> list[str]:
        return sorted(i["id"] for i in items["items"])

    async def q(**params: Any) -> dict[str, Any]:
        return ok(await client.get(GUARANTEES, params=params, headers=ws.headers()))

    assert ids(await q(direction="received")) == [recv["id"]]
    assert ids(await q(direction="issued")) == sorted([near["id"], far["id"]])
    assert ids(await q(status="draft")) == [recv["id"]]
    assert ids(await q(status="active")) == sorted([near["id"], far["id"]])
    assert ids(await q(expiring_within_days=30)) == [near["id"]]
    assert ids(await q(expiring_within_days=15)) == [near["id"]]  # 20 Dec is 15 days away
    assert ids(await q(expiring_within_days=14)) == []
    assert ids(await q(expiring_within_days=200)) == sorted([near["id"], far["id"]])
    assert ids(await q(linked_record=so["id"])) == [far["id"]]
    assert ids(await q(linked_record=str(uuid.uuid4()))) == []
    page = await q(limit=2)
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = await q(limit=2, cursor=page["next_cursor"])
    assert [i["id"] for i in rest["items"]] == [near["id"]]
    assert rest["next_cursor"] is None
    assert (
        await client.get(GUARANTEES, params={"direction": "x"}, headers=ws.headers())
    ).status_code == 422


async def test_ac1_unknown_guarantee_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    missing = uuid.uuid4()
    assert (await client.get(f"{GUARANTEES}/{missing}", headers=ws.headers())).status_code == 404
    fake = {"id": str(missing), "version": 1}
    assert (await move(client, ws, fake, "active")).status_code == 404
    assert (await event(client, ws, fake, "release")).status_code == 404
    patched = await client.patch(
        f"{GUARANTEES}/{missing}", json={"notes": "x"}, headers=if_match(ws.headers(), 1)
    )
    assert patched.status_code == 404


# ---------------------------------------------------------------- AC2


async def test_ac2_reduction_and_claim(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await activate(client, ws, await make(client, ws))
    r = await event(client, ws, made, "reduction", "2027-01-15", amount="20000", note="Delivery 1")
    reduced = ok(r, 201)
    assert reduced["status"] == "reduced"
    assert reduced["current_amount"] == "20000.0000"
    assert reduced["amount"] == "30000.0000"
    assert reduced["version"] == made["version"] + 1
    assert r.headers["ETag"] == f'W/"{reduced["version"]}"'
    [ev] = reduced["events"]
    assert (ev["kind"], ev["on_date"], ev["amount"], ev["note"]) == (
        "reduction",
        "2027-01-15",
        "20000.0000",
        "Delivery 1",
    )

    # A higher (or equal) amount is refused; so is one that doesn't fit the currency.
    for amount in ("25000", "20000"):
        refused = await event(client, ws, reduced, "reduction", amount=amount)
        assert (refused.status_code, code(refused)) == (422, "reduction_not_lower"), amount
    again = ok(await event(client, ws, reduced, "reduction", "2027-02-01", amount="12000.50"), 201)
    assert (again["status"], again["current_amount"]) == ("reduced", "12000.5000")

    # A claim pending changes nothing; a claim paid moves it to claimed.
    pending = ok(
        await event(
            client,
            ws,
            again,
            "claim",
            "2027-02-10",
            amount="5000",
            result="pending",
            note="Docs sent",
        ),
        201,
    )
    assert pending["status"] == "reduced"
    paid = ok(
        await event(client, ws, pending, "claim", "2027-02-20", amount="5000", result="paid"), 201
    )
    assert paid["status"] == "claimed"
    assert [e["kind"] for e in paid["events"]] == ["reduction", "reduction", "claim", "claim"]
    assert [e["result"] for e in paid["events"]][2:] == ["pending", "paid"]
    # Part of it is still outstanding (7,000.50): the timers stay armed. It can still be released.
    assert len(await _timers(ws, made["id"], "pending")) == 4
    released = ok(await move(client, ws, paid, "released"))
    assert released["status"] == "released"
    assert released["events"][-1]["kind"] == "release"


async def test_ac2_a_refused_claim_leaves_the_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    refused = ok(await event(client, ws, made, "claim", amount="1000", result="refused"), 201)
    assert refused["status"] == "active"
    assert refused["events"][0]["result"] == "refused"
    assert len(await _timers(ws, made["id"], "pending")) == 4


async def test_ac2_event_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await activate(client, ws, await make(client, ws))
    cases: list[tuple[dict[str, Any], str]] = [
        ({"kind": "reduction"}, "amount_required"),
        ({"kind": "claim", "amount": "100"}, "result_required"),
        ({"kind": "claim", "result": "paid"}, "amount_required"),
        ({"kind": "claim", "amount": "30000.01", "result": "paid"}, "claim_exceeds_amount"),
        ({"kind": "reduction", "amount": "1.005"}, "amount_precision"),
        ({"kind": "extension", "on_date": "2027-03-31"}, "extension_not_later"),
        ({"kind": "extension", "on_date": "2027-03-01"}, "extension_not_later"),
        ({"kind": "release", "amount": "5"}, "event_invalid"),
        ({"kind": "extension", "result": "paid", "on_date": "2027-06-01"}, "event_invalid"),
        (
            {"kind": "claim", "amount": "5", "result": "paid", "on_date": "2026-11-01"},
            "event_before_issue",
        ),
    ]
    for payload, expected in cases:
        r = await client.post(
            f"{GUARANTEES}/{made['id']}/events",
            json={"on_date": "2026-12-05", **payload},
            headers=if_match(ws.headers(), made["version"]),
        )
        assert r.status_code == 422, (payload, r.text)
        assert code(r) == expected, payload
    for bad in (
        {"kind": "reduction", "amount": "0", "on_date": "2026-12-05"},
        {"kind": "nothing", "on_date": "2026-12-05"},
        {"kind": "release"},
    ):
        r = await client.post(
            f"{GUARANTEES}/{made['id']}/events",
            json=bad,
            headers=if_match(ws.headers(), made["version"]),
        )
        assert r.status_code == 422, bad
    # Nothing above wrote anything.
    assert (await _get(client, ws, made))["version"] == made["version"]
    assert (await _get(client, ws, made))["events"] == []


async def test_ac2_events_need_a_live_guarantee_and_the_current_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await make(client, ws)
    refused = await event(client, ws, draft, "reduction", amount="100")
    assert (refused.status_code, code(refused)) == (409, "event_not_allowed")
    active = await activate(client, ws, draft)
    stale = await event(client, ws, active, "reduction", amount="100", version=1)
    assert stale.status_code == 412
    no_tag = await client.post(
        f"{GUARANTEES}/{active['id']}/events",
        json={"kind": "release", "on_date": "2026-12-05"},
        headers=ws.headers(),
    )
    assert no_tag.status_code == 428
    released = ok(await event(client, ws, active, "release", note="Original returned"), 201)
    assert released["status"] == "released"
    assert released["status_reason"] == "Original returned"
    # Status before version: the old ETag on a released guarantee still gets the 409.
    after = await event(client, ws, active, "reduction", amount="100")
    assert (after.status_code, code(after)) == (409, "event_not_allowed")


async def test_ac2_an_extension_moves_the_expiry_and_the_timers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws, claim_period_end=None))
    extended = ok(await event(client, ws, made, "extension", "2027-06-30", note="Bank agreed"), 201)
    assert extended["expiry_date"] == "2027-06-30"
    assert extended["status"] == "active"
    assert extended["days_to_expiry"] == 207
    assert extended["events"][0]["kind"] == "extension"
    pending = await _timers(ws, made["id"], "pending")
    assert sorted(t.payload["on"] for t in pending) == [
        "2027-05-31",
        "2027-06-23",
        "2027-06-30",
        "2027-07-01",
    ]
    entry = (await _audit(ws, made["id"]))[-1]
    assert entry.changes["expiry_date"] == {"from": "2027-03-31", "to": "2027-06-30"}


async def test_ac2_concurrent_reductions_do_not_both_apply(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    import asyncio

    made = await activate(client, ws, await make(client, ws))
    one, two = await asyncio.gather(
        event(client, ws, made, "reduction", amount="10000"),
        event(client, ws, made, "reduction", amount="9000"),
    )
    assert sorted([one.status_code, two.status_code]) == [201, 412]
    assert len((await _get(client, ws, made))["events"]) == 1


# ---------------------------------------------------------------- AC3


async def test_ac3_timers_and_expiry(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPERATIONS)
    made = await activate(client, ws, await make(client, ws, our_ref="BG-30K"))
    timers = await _timers(ws, made["id"], "pending")
    assert [t.payload["threshold"] for t in timers] == [
        "expiry_30",
        "expiry_7",
        "claim_end",
        "lapse",
    ]
    assert all(t.kind == "guarantee_deadline" for t in timers)
    assert timers[0].due_at == datetime(2027, 3, 1, tzinfo=UTC)  # 00:00 (UTC workspace)
    assert timers[0].dedupe_key == f"bank_guarantee:{made['id']}:expiry_30:2027-03-01"

    # The day before, nothing.
    assert await _fire(ws, datetime(2027, 2, 28, 23, 0, tzinfo=UTC)) == 0
    assert await _notes(ws, made["id"]) == []

    # 30 days before expiry: one alert for finance (owner + finance member), none for ops.
    at30 = datetime(2027, 3, 1, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at30) == 1
    alerts = [n for n in await _notes(ws, made["id"]) if n.kind == "expiry_reminder"]
    assert len(alerts) == 2
    assert all("BG-30K" in n.title and "30,000.00" in n.title for n in alerts)
    assert all("31 Mar 2027" in n.title and "30 days left" in n.title for n in alerts)
    assert (alerts[0].subject_type, alerts[0].subject_id) == (
        "bank_guarantee",
        uuid.UUID(made["id"]),
    )
    bell = ok(await client.get(f"{API}/notifications", headers=finance))
    assert any(n["subject_id"] == made["id"] for n in bell["items"])
    quiet = ok(await client.get(f"{API}/notifications", headers=ops))
    assert not any(n.get("subject_id") == made["id"] for n in quiet["items"])
    [deadline] = await _events(ws, made["id"], "bank_guarantee.deadline")
    assert (deadline.payload["threshold"], deadline.payload["actor"]) == ("expiry_30", "system")
    assert "30000" not in str(deadline.payload)
    # The same window again: nothing more.
    assert await _fire(ws, at30) == 0

    # 7 days before: a second alert (a different threshold).
    assert await _fire(ws, datetime(2027, 3, 24, 1, 0, tzinfo=UTC)) == 1
    assert len([n for n in await _notes(ws, made["id"]) if n.kind == "expiry_reminder"]) == 4
    assert any("7 days left" in n.title for n in await _notes(ws, made["id"]))

    # On the expiry date itself the guarantee is still active (the claim period runs on).
    assert await _fire(ws, datetime(2027, 4, 1, 0, 5, tzinfo=UTC)) == 0
    assert (await _get(client, ws, made))["status"] == "active"

    # The claim period ends: the third alert, but still active.
    assert await _fire(ws, datetime(2027, 4, 15, 0, 5, tzinfo=UTC)) == 1
    claim_alerts = [n for n in await _notes(ws, made["id"]) if "claim period ends" in n.title]
    assert len(claim_alerts) == 2
    assert (await _get(client, ws, made))["status"] == "active"
    assert len(await _events(ws, made["id"], "bank_guarantee.deadline")) == 3

    # Only after it: expired.
    at = datetime(2027, 4, 16, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at) == 1
    with clock.frozen_at(at):
        expired = await _get(client, ws, made)
    assert expired["status"] == "expired"
    assert expired["version"] == made["version"] + 1
    assert expired["days_to_expiry"] == -16
    [ev] = await _events(ws, made["id"], "bank_guarantee.expired")
    assert ev.payload["actor"] == "system"
    assert await _fire(ws, at) == 0
    assert len(await _notes(ws, made["id"])) == 6
    assert await _timers(ws, made["id"], "pending") == []


async def test_ac3_a_reduced_guarantee_keeps_its_timers_and_expires(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws, claim_period_end=None))
    reduced = ok(await event(client, ws, made, "reduction", amount="10000"), 201)
    assert reduced["status"] == "reduced"
    assert len(await _timers(ws, made["id"], "pending")) == 4
    assert await _fire(ws, datetime(2027, 4, 1, 0, 5, tzinfo=UTC)) == 4  # alerts and the lapse
    assert (await _get(client, ws, made))["status"] == "expired"


async def test_ac3_released_before_means_no_alerts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    released = ok(await move(client, ws, made, "released", reason="Original returned"))
    assert released["status_reason"] == "Original returned"
    assert await _timers(ws, made["id"], "pending") == []
    assert await _fire(ws, datetime(2027, 6, 1, tzinfo=UTC)) == 0
    assert await _notes(ws, made["id"]) == []
    assert await _events(ws, made["id"], "bank_guarantee.deadline") == []
    assert (await _get(client, ws, made))["status"] == "released"


async def test_ac3_cancelled_means_no_alerts_either(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    ok(await move(client, ws, made, "cancelled", reason="Contract fell through"))
    assert await _fire(ws, datetime(2027, 6, 1, tzinfo=UTC)) == 0
    assert await _notes(ws, made["id"]) == []


async def test_ac3_a_redelivered_timer_adds_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    at = datetime(2027, 3, 1, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at) == 1
    first = next(t for t in await _timers(ws, made["id"]) if t.payload["threshold"] == "expiry_30")
    notes_before = len(await _notes(ws, made["id"]))
    # At-least-once delivery: the same job again.
    await _deliver(ws, _job(first))
    assert len(await _events(ws, made["id"], "bank_guarantee.deadline")) == 1
    assert len(await _notes(ws, made["id"])) == notes_before


async def test_ac3_stale_timers_are_no_ops(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await activate(client, ws, await make(client, ws))
    timers = {t.payload["threshold"]: t for t in await _timers(ws, made["id"])}
    # A date that is no longer the guarantee's.
    await _deliver(ws, _job(timers["expiry_30"], on="2027-02-01"))
    await _deliver(ws, _job(timers["lapse"], on="2027-04-01"))
    # An unknown threshold.
    await _deliver(ws, _job(timers["expiry_7"], threshold="whenever"))
    assert await _events(ws, made["id"], "bank_guarantee.deadline") == []
    assert (await _get(client, ws, made))["status"] == "active"
    # A guarantee that is not in force any more.
    ok(await move(client, ws, made, "released"))
    await _deliver(ws, _job(timers["expiry_30"]))
    await _deliver(ws, _job(timers["lapse"]))
    assert await _events(ws, made["id"], "bank_guarantee.deadline") == []
    assert (await _get(client, ws, made))["status"] == "released"


async def test_ac3_alerts_for_days_already_past_are_not_armed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Expires in 5 days: the 30- and 7-day alerts are behind us; the expiry-day alert and the
    # lapse are still ahead.
    made = await activate(
        client, ws, await make(client, ws, expiry_date="2026-12-10", claim_period_end=None)
    )
    pending = await _timers(ws, made["id"], "pending")
    assert [t.payload["threshold"] for t in pending] == ["claim_end", "lapse"]


async def test_ac3_the_handler_is_registered_and_labelled() -> None:
    from app.core import copy
    from app.services.timer_handlers import default_registry

    assert "guarantee_deadline" in default_registry().kinds()
    assert copy.TIMER_KIND_LABELS["guarantee_deadline"]


# ---------------------------------------------------------------- AC4


async def test_ac4_validation_and_transitions(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await parties(client, ws)
    so = await sales_order(client, ws, p.beneficiary)
    lc = await create_lc(client, ws)

    # Two linked records, or an unknown one: 422.
    for extra in (
        {"sales_order_id": so["id"], "lc_id": lc["id"]},
        {"sales_order_id": so["id"], "purchase_order_id": str(uuid.uuid4())},
        {"sales_order_id": str(uuid.uuid4())},
        {"purchase_order_id": str(uuid.uuid4())},
        {"lc_id": str(uuid.uuid4())},
        {"customs_declaration_id": str(uuid.uuid4())},
    ):
        r = await client.post(GUARANTEES, json=p.body(**extra), headers=ws.headers())
        assert (r.status_code, code(r)) == (422, "linked_record_invalid"), extra

    # A claim period before the issue date.
    r = await client.post(
        GUARANTEES, json=p.body(claim_period_end="2026-12-04"), headers=ws.headers()
    )
    assert (r.status_code, code(r)) == (422, "claim_period_before_issue")
    r = await client.post(GUARANTEES, json=p.body(expiry_date="2026-12-04"), headers=ws.headers())
    assert (r.status_code, code(r)) == (422, "expiry_before_issue")
    # A claim period before the expiry date is fine.
    ok(
        await client.post(
            GUARANTEES, json=p.body(claim_period_end="2027-03-01"), headers=ws.headers()
        ),
        201,
    )

    # Parties: the bank must be a bank; every party must exist.
    not_bank = await client.post(
        GUARANTEES, json=p.body(issuing_bank_id=p.beneficiary), headers=ws.headers()
    )
    assert (not_bank.status_code, code(not_bank)) == (422, "party_role_mismatch")
    for field, expected in (
        ("issuing_bank_id", "bank_not_found"),
        ("applicant_id", "party_not_found"),
        ("beneficiary_id", "party_not_found"),
    ):
        r = await client.post(
            GUARANTEES, json=p.body(**{field: str(uuid.uuid4())}), headers=ws.headers()
        )
        assert (r.status_code, code(r)) == (422, expected), field

    # Currency and amounts.
    r = await client.post(GUARANTEES, json=p.body(currency="XXQ"), headers=ws.headers())
    assert (r.status_code, code(r)) == (422, "currency_invalid")
    r = await client.post(
        GUARANTEES, json=p.body(currency="JPY", amount="100.5"), headers=ws.headers()
    )
    assert (r.status_code, code(r)) == (422, "amount_precision")
    for bad in ({"amount": "0"}, {"direction": "both"}, {"purpose": "fun"}, {"colour": "red"}):
        r = await client.post(GUARANTEES, json=p.body(**bad), headers=ws.headers())
        assert r.status_code == 422, bad

    # Patching a link to a second record is refused too; moving it to another one is fine.
    made = await make(client, ws, p, sales_order_id=so["id"])
    r = await client.patch(
        f"{GUARANTEES}/{made['id']}",
        json={"lc_id": lc["id"]},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert (r.status_code, code(r)) == (422, "linked_record_invalid")
    switched = ok(
        await client.patch(
            f"{GUARANTEES}/{made['id']}",
            json={"lc_id": lc["id"], "sales_order_id": None},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert switched["linked"]["type"] == "lc"
    assert switched["sales_order_id"] is None

    # Transitions the status doesn't allow are 409.
    g = await make(client, ws, p)
    for to in ("released",):
        r = await move(client, ws, g, to)
        assert (r.status_code, code(r)) == (409, "transition_not_allowed"), to
    need_reason = await move(client, ws, g, "cancelled")
    assert (need_reason.status_code, code(need_reason)) == (422, "reason_required")
    g = await activate(client, ws, g)
    again = await move(client, ws, g, "active")
    assert (again.status_code, code(again)) == (409, "transition_not_allowed")
    bad_to = await move(client, ws, g, "expired")
    assert bad_to.status_code == 422
    stale = await move(client, ws, g, "released", version=1)
    assert stale.status_code == 412
    released = ok(await move(client, ws, g, "released"))
    for to in ("active", "released"):
        r = await move(client, ws, released, to)
        assert (r.status_code, code(r)) == (409, "transition_not_allowed"), to
    r = await move(client, ws, released, "cancelled", reason="too late")
    assert (r.status_code, code(r)) == (409, "transition_not_allowed")
    # Status before version: the stale ETag on a closed record still gets the 409.
    r = await move(client, ws, released, "active", version=1)
    assert (r.status_code, code(r)) == (409, "transition_not_allowed")
    # A released guarantee can't be edited.
    r = await client.patch(
        f"{GUARANTEES}/{g['id']}",
        json={"notes": "x"},
        headers=if_match(ws.headers(), released["version"]),
    )
    assert (r.status_code, code(r)) == (409, "not_editable")
    # Cancelling a draft needs and keeps its reason.
    draft = await make(client, ws, p)
    cancelled = ok(await move(client, ws, draft, "cancelled", reason="Contract fell through"))
    assert (cancelled["status"], cancelled["status_reason"]) == (
        "cancelled",
        "Contract fell through",
    )


async def test_ac4_a_customs_record_can_be_linked(client: httpx.AsyncClient, ws: Workspace) -> None:
    from tests.integration.customs.conftest import declaration, make_shipment

    shipment = await make_shipment(client, ws)
    decl = await declaration(client, ws, shipment["id"])
    made = await make(client, ws, purpose="customs", customs_declaration_id=decl["id"])
    assert made["linked"]["type"] == "customs_declaration"
    assert made["linked"]["id"] == decl["id"]
    assert made["linked"]["ref"] == decl["number"]


async def test_ac4_a_purchase_order_can_be_linked(client: httpx.AsyncClient, ws: Workspace) -> None:
    from tests.integration.orders_support import PO, line, product
    from tests.integration.orders_support import party as order_party

    supplier = await order_party(client, ws, "Gujarat Solvents Synthetic", ["supplier"])
    prod = await product(client, ws, "ACE-BG1", "Acetone (synthetic)")
    po = ok(
        await client.post(
            PO,
            json={
                "supplier_id": supplier,
                "currency": "USD",
                "lines": [line(prod)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    made = await make(
        client, ws, direction="received", purpose="performance", purchase_order_id=po["id"]
    )
    assert made["linked"] == {"type": "purchase_order", "id": po["id"], "ref": po["ref"]}


# ---------------------------------------------------------------- AC5


async def test_ac5_permissions_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await parties(client, ws)
    made = await make(client, ws, p)
    active = await activate(client, ws, made)
    version = active["version"]

    # No finance:read, no reads and no writes.
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER, Role.PURCHASING):
        headers = await ws.add_member(role)
        assert (await client.get(GUARANTEES, headers=headers)).status_code == 403, role
        assert (await client.get(f"{GUARANTEES}/{made['id']}", headers=headers)).status_code == 403
        assert (await client.post(GUARANTEES, json=p.body(), headers=headers)).status_code == 403
        assert (await move(client, ws, active, "released", headers=headers)).status_code == 403
        assert (
            await event(client, ws, active, "reduction", amount="1", headers=headers)
        ).status_code == 403
    # finance:read without finance:write (admin) reads but doesn't write.
    admin = await ws.add_member(Role.ADMIN)
    assert ok(await client.get(f"{GUARANTEES}/{made['id']}", headers=admin))["id"] == made["id"]
    assert len(ok(await client.get(GUARANTEES, headers=admin))["items"]) == 1
    assert (await client.post(GUARANTEES, json=p.body(), headers=admin)).status_code == 403
    assert (
        await client.patch(
            f"{GUARANTEES}/{made['id']}", json={"notes": "x"}, headers=if_match(admin, version)
        )
    ).status_code == 403
    assert (await move(client, ws, active, "released", headers=admin)).status_code == 403
    assert (
        await event(client, ws, active, "reduction", amount="1", headers=admin)
    ).status_code == 403
    # Finance writes.
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.post(GUARANTEES, json=p.body(), headers=finance)).status_code == 201
    ok(await event(client, ws, active, "reduction", amount="1000", headers=finance), 201)

    # Another workspace sees nothing of it and can't touch it (404, never 403).
    foreign = other_ws.headers()
    assert ok(await client.get(GUARANTEES, headers=foreign))["items"] == []
    assert (await client.get(f"{GUARANTEES}/{made['id']}", headers=foreign)).status_code == 404
    assert (await move(client, other_ws, active, "released", headers=foreign)).status_code == 404
    assert (await event(client, other_ws, active, "release", headers=foreign)).status_code == 404
    assert (
        await client.patch(
            f"{GUARANTEES}/{made['id']}", json={"notes": "x"}, headers=if_match(foreign, version)
        )
    ).status_code == 404
    # Nor can it name our parties for its own guarantee.
    r = await client.post(GUARANTEES, json=p.body(), headers=foreign)
    assert (r.status_code, code(r)) == (422, "party_not_found")
    # Nor link our order.
    so = await sales_order(client, ws, p.beneficiary)
    mine = await make(client, ws, p, sales_order_id=so["id"])
    assert mine["linked"]["id"] == so["id"]
    other_p = await parties(client, other_ws)
    r = await client.post(GUARANTEES, json=other_p.body(sales_order_id=so["id"]), headers=foreign)
    assert (r.status_code, code(r)) == (422, "linked_record_invalid")


async def test_ac5_rows_are_isolated_by_row_level_security(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    ok(await event(client, ws, made, "reduction", amount="1000"), 201)
    for model in (BankGuarantee, BankGuaranteeEvent):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
        async with tenant_session(ctx(ws), ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 1


async def test_ac5_a_member_limited_to_one_entity_sees_only_its_guarantees(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    dxb = await dubai_entity(client, ws)
    p = await parties(client, ws)
    home = await make(client, ws, p)
    dubai = await make(client, ws, p, headers={**ws.headers(), "X-Entity-Id": dxb["id"]})
    assert dubai["id"] != home["id"]
    finance, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = ok(await client.get(GUARANTEES, headers=finance))
    assert [g["id"] for g in listed["items"]] == [dubai["id"]]
    assert (await client.get(f"{GUARANTEES}/{home['id']}", headers=finance)).status_code == 404
    assert ok(await client.get(f"{GUARANTEES}/{dubai['id']}", headers=finance))["id"] == dubai["id"]
    assert (await move(client, ws, home, "active", headers=finance)).status_code == 404
    assert ok(await move(client, ws, dubai, "active", headers=finance))["status"] == "active"
    # Nothing of the home entity's guarantee changed; the owner sees both.
    assert (await _get(client, ws, home))["status"] == "draft"
    assert len(ok(await client.get(GUARANTEES, headers=ws.headers()))["items"]) == 2


async def test_ac5_a_guarantee_is_a_record_with_comments_and_search(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws, our_ref="BG-SEARCH-1", bank_ref="SBLC-8812")
    comment = ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "bank_guarantee",
                "subject_id": made["id"],
                "body": "Text agreed",
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert comment["subject_type"] == "bank_guarantee"
    for term in ("SBLC-8812", "BG-SEARCH-1"):
        found = ok(
            await client.get(
                f"{API}/search",
                params={"q": term, "types": "bank_guarantee"},
                headers=ws.headers(),
            )
        )
        assert [h["subject_id"] for h in found["items"]] == [made["id"]], term
    ops = await ws.add_member(Role.OPERATIONS)
    assert (
        ok(await client.get(f"{API}/search", params={"q": "SBLC-8812"}, headers=ops))["items"] == []
    )
    denied = await client.post(
        f"{API}/comments",
        json={"subject_type": "bank_guarantee", "subject_id": made["id"], "body": "Nope"},
        headers=ops,
    )
    assert denied.status_code in (403, 404)


# ---------------------------------------------------------------- review round


async def test_ac2_paid_claims_count_against_the_outstanding_amount(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    first = ok(await event(client, ws, made, "claim", amount="20000", result="paid"), 201)
    assert (first["status"], first["current_amount"]) == ("claimed", "10000.0000")
    over = await event(client, ws, first, "claim", amount="10000.01", result="paid")
    assert (over.status_code, code(over)) == (422, "claim_exceeds_amount")
    last = ok(await event(client, ws, first, "claim", amount="10000", result="paid"), 201)
    assert last["current_amount"] == "0.0000"
    again = await event(client, ws, last, "claim", amount="1", result="paid")
    assert (again.status_code, code(again)) == (422, "claim_exceeds_amount")


async def test_ac3_a_part_paid_guarantee_still_lapses(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    part = ok(await event(client, ws, made, "claim", amount="20000", result="paid"), 201)
    assert part["status"] == "claimed"
    assert len(await _timers(ws, made["id"], "pending")) == 4
    await _fire(ws, datetime(2027, 4, 16, 0, 5, tzinfo=UTC))
    assert (await _get(client, ws, made))["status"] == "expired"
    assert await _timers(ws, made["id"], "pending") == []
    assert await _fire(ws, datetime(2027, 4, 17, 0, 5, tzinfo=UTC)) == 0


async def test_ac3_a_fully_paid_guarantee_has_no_timers_and_stays_claimed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    full = ok(await event(client, ws, made, "claim", amount="30000", result="paid"), 201)
    assert full["status"] == "claimed"
    assert await _timers(ws, made["id"], "pending") == []
    await _fire(ws, datetime(2027, 4, 16, 0, 5, tzinfo=UTC))
    assert (await _get(client, ws, made))["status"] == "claimed"


async def test_ac3_a_pending_claim_can_still_be_settled_after_the_lapse(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    pending = ok(
        await event(client, ws, made, "claim", "2027-04-10", amount="4000", result="pending"), 201
    )
    await _fire(ws, datetime(2027, 4, 16, 0, 5, tzinfo=UTC))
    expired = await _get(client, ws, pending)
    assert expired["status"] == "expired"
    paid = ok(
        await event(client, ws, expired, "claim", "2027-04-20", amount="4000", result="paid"), 201
    )
    assert (paid["status"], paid["current_amount"]) == ("claimed", "26000.0000")


async def test_ac3_a_lapsed_guarantee_without_a_pending_claim_takes_no_claim(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await activate(client, ws, await make(client, ws))
    await _fire(ws, datetime(2027, 4, 16, 0, 5, tzinfo=UTC))
    expired = await _get(client, ws, made)
    r = await event(client, ws, expired, "claim", "2027-04-20", amount="4000", result="paid")
    assert (r.status_code, code(r)) == (409, "event_not_allowed")


async def test_ac5_a_guarantee_takes_the_entity_of_the_record_it_secures(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from app.models.orders import SalesOrder
    from tests.integration.masters import support as masters

    dxb = await dubai_entity(client, ws)
    dubai_headers = {**ws.headers(), "X-Entity-Id": dxb["id"]}
    so = await masters.sales_order(
        client,
        ws,
        await masters.customer(client, ws),
        await masters.acetone(client, ws),
        headers=dubai_headers,
    )
    # Recorded under the default entity, but secures a Dubai order: it belongs to Dubai.
    made = await make(client, ws, sales_order_id=so["id"])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        mine = (
            await s.execute(
                select(BankGuarantee.entity_id).where(BankGuarantee.id == uuid.UUID(made["id"]))
            )
        ).scalar_one()
        theirs = (
            await s.execute(
                select(SalesOrder.entity_id).where(SalesOrder.id == uuid.UUID(so["id"]))
            )
        ).scalar_one()
    assert mine == theirs == uuid.UUID(dxb["id"])
