"""Bank facilities over HTTP (BNK-05): a facility for a bank party with the pack's
name for its kind, drawdowns with the due date from the tenor and the availability maths, the
limit and currency refusals and the audited excess, the due timer through the real dispatcher
(overdue, one alert for finance, idempotent), repayment and archiving, concurrency and
idempotency, permissions and tenant isolation. Synthetic data."""

from __future__ import annotations

import asyncio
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
from app.models.bank_facility import FacilityDrawdown
from app.models.notification import Notification
from app.models.outbox import Timer
from app.repositories.unit_of_work import UnitOfWork
from app.services.facility_timers import handle_drawdown_due
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import bank, create_submission
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, customer, if_match, ok, shipment

FACILITIES = f"{API}/bank-facilities"
# The ticket's example day: money is drawn today.
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def body(bank_id: str, **kw: Any) -> dict[str, Any]:
    return {
        "bank_id": bank_id,
        "kind": "pre_shipment_fc",
        "name": "PCFC - USD",
        "currency": "USD",
        "limit_amount": "500000",
        "tenor_days": 180,
        **kw,
    }


async def make(
    client: httpx.AsyncClient,
    ws: Workspace,
    bank_id: str | None = None,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    bank_id = bank_id or await bank(client, ws)
    r = await client.post(FACILITIES, json=body(bank_id, **kw), headers=headers or ws.headers())
    return ok(r, code)


async def draw(
    client: httpx.AsyncClient,
    ws: Workspace,
    f: dict[str, Any],
    amount: str = "120000",
    *,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{FACILITIES}/{f['id']}/drawdowns",
        json={"amount": amount, "drawn_on": "2026-12-03", **kw},
        headers=headers or ws.headers(),
    )


async def repay(
    client: httpx.AsyncClient,
    ws: Workspace,
    f: dict[str, Any],
    drawdown_id: str,
    repaid_on: str = "2026-12-03",
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    base = headers or ws.headers()
    return await client.post(
        f"{FACILITIES}/{f['id']}/drawdowns/{drawdown_id}/repay",
        json={"repaid_on": repaid_on},
        headers=if_match(base, version) if version is not None else base,
    )


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def _get(client: httpx.AsyncClient, ws: Workspace, f: dict[str, Any]) -> dict[str, Any]:
    return ok(await client.get(f"{FACILITIES}/{f['id']}", headers=ws.headers()))


async def _fire(ws: Workspace, at: datetime) -> int:
    with clock.frozen_at(at):
        return (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at)).fired


async def _events(ws: Workspace, facility_id: str, type_: str | None = None) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(facility_id))
        if type_ is not None:
            stmt = stmt.where(DomainEvent.type == type_)
        return list((await s.execute(stmt.order_by(DomainEvent.created_at))).scalars().all())


async def _audit(ws: Workspace, facility_id: str) -> list[AuditLog]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_id == uuid.UUID(facility_id))
        return list((await s.execute(stmt.order_by(AuditLog.created_at))).scalars().all())


async def _timers(ws: Workspace, drawdown_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.subject_id == uuid.UUID(drawdown_id))
        return list((await s.execute(stmt)).scalars().all())


async def _notes(ws: Workspace, facility_id: str) -> list[Notification]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Notification).where(Notification.subject_id == uuid.UUID(facility_id))
        return list((await s.execute(stmt)).scalars().all())


# ---------------------------------------------------------------- AC1


async def test_ac1_create_with_pack_label(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id = await bank(client, ws, "Synthetic Trade Bank")
    r = await client.post(
        FACILITIES,
        json=body(bank_id, kind="pre_shipment", name="Packing credit - INR", currency="INR"),
        headers=ws.headers(),
    )
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["kind"] == "pre_shipment"
    assert made["kind_label"] == "Packing credit"  # the IN workspace's pack
    assert (made["drawn_amount"], made["available_amount"]) == ("0.0000", "500000.0000")
    assert (made["utilised_pct"], made["drawdowns"]) == ("0.00", [])
    assert made["bank_name"].startswith("Synthetic Trade Bank")
    assert made["bank_id"] == bank_id
    assert (made["limit_amount"], made["tenor_days"]) == ("500000.0000", 180)
    assert made["archived_at"] is None
    pcfc = await make(client, ws, bank_id)
    assert pcfc["kind_label"] == "PCFC"


async def test_ac1_other_countries_use_the_generic_label(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    made = await make(client, de, kind="pre_shipment")
    assert made["kind_label"] == "Pre-shipment credit"
    again = ok(await client.get(f"{FACILITIES}/{made['id']}", headers=de.headers()))
    assert again["kind_label"] == "Pre-shipment credit"


async def test_ac1_every_kind_is_accepted_and_labelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bank_id = await bank(client, ws)
    labels = {}
    for kind in (
        "pre_shipment",
        "pre_shipment_fc",
        "bill_discounting",
        "bill_negotiation",
        "overdraft",
        "import_loan",
        "trade_loan",
    ):
        labels[kind] = (await make(client, ws, bank_id, kind=kind))["kind_label"]
    assert labels["pre_shipment"] == "Packing credit"
    assert labels["trade_loan"] == "Trade loan"
    assert len(labels) == 7


async def test_ac1_audit_and_event_on_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws, limit_amount="123456.75")
    [event] = await _events(ws, made["id"])
    assert event.type == "bank_facility.created"
    assert "123456" not in str(event.payload)  # events carry no amounts
    [entry] = await _audit(ws, made["id"])
    assert "123,456.75" in (entry.summary or "")


async def test_ac1_the_bank_must_be_a_bank(client: httpx.AsyncClient, ws: Workspace) -> None:
    buyer = await customer(client, ws)
    r = await client.post(FACILITIES, json=body(buyer), headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == "party_role_mismatch"
    ghost = await client.post(FACILITIES, json=body(str(uuid.uuid4())), headers=ws.headers())
    assert (ghost.status_code, code(ghost)) == (422, "bank_not_found")


@pytest.mark.parametrize(
    ("overrides", "status", "error"),
    [
        ({"currency": "ABC"}, 422, "currency_invalid"),
        ({"limit_amount": "100.123"}, 422, "amount_precision"),
        ({"currency": "JPY", "limit_amount": "1000.5"}, 422, "amount_precision"),
        ({"sanctioned_on": "2026-06-01", "review_on": "2026-05-01"}, 422, "review_before_sanction"),
    ],
)
async def test_ac1_validation_codes(
    client: httpx.AsyncClient,
    ws: Workspace,
    overrides: dict[str, Any],
    status: int,
    error: str,
) -> None:
    bank_id = await bank(client, ws)
    r = await client.post(FACILITIES, json=body(bank_id, **overrides), headers=ws.headers())
    assert r.status_code == status, r.text
    assert code(r) == error


@pytest.mark.parametrize(
    "overrides",
    [
        {"limit_amount": "0"},
        {"kind": "packing_credit"},
        {"tenor_days": 0},
        {"interest_rate_pct": "120"},
        {"name": ""},
    ],
)
async def test_ac1_malformed_bodies_are_422(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    bank_id = await bank(client, ws)
    r = await client.post(FACILITIES, json=body(bank_id, **overrides), headers=ws.headers())
    assert r.status_code == 422


async def test_ac1_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    bank_id = await bank(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"fac-{uuid.uuid4().hex[:8]}"}
    first = ok(await client.post(FACILITIES, json=body(bank_id), headers=headers), 201)
    second = ok(await client.post(FACILITIES, json=body(bank_id), headers=headers), 201)
    assert first["id"] == second["id"]
    listed = ok(await client.get(FACILITIES, headers=ws.headers()))
    assert len(listed["items"]) == 1


async def test_ac1_patch_and_conflicts(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws)
    other_bank = await bank(client, ws, "Second Synthetic Bank")
    r = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={
            "limit_amount": "750000",
            "name": "PCFC - USD (enhanced)",
            "interest_rate_pct": "7.25",
            "bank_id": other_bank,
            "notes": "Enhanced at review",
        },
        headers=if_match(ws.headers(), made["version"]),
    )
    changed = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert (changed["limit_amount"], changed["available_amount"]) == ("750000.0000", "750000.0000")
    assert changed["interest_rate_pct"] == "7.2500"
    assert changed["bank_id"] == other_bank
    assert changed["notes"] == "Enhanced at review"
    [_, updated] = await _events(ws, made["id"])
    assert updated.type == "bank_facility.updated"
    assert "limit_amount" in updated.payload["fields"]
    # The old ETag is refused (412), a missing one too (428).
    stale = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={"notes": "late"},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert stale.status_code == 412
    none = await client.patch(
        f"{FACILITIES}/{made['id']}", json={"notes": "x"}, headers=ws.headers()
    )
    assert none.status_code == 428
    # Nothing changed: no new version.
    same = ok(
        await client.patch(
            f"{FACILITIES}/{made['id']}",
            json={"notes": "Enhanced at review"},
            headers=if_match(ws.headers(), changed["version"]),
        )
    )
    assert same["version"] == changed["version"]
    # The bank on a patch is checked too.
    buyer = await customer(client, ws)
    bad = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={"bank_id": buyer},
        headers=if_match(ws.headers(), changed["version"]),
    )
    assert (bad.status_code, code(bad)) == (422, "party_role_mismatch")
    # The kind is not editable.
    kind = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={"kind": "overdraft"},
        headers=if_match(ws.headers(), changed["version"]),
    )
    assert kind.status_code == 422


async def test_ac1_currency_changes_only_before_the_first_drawdown(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    switched = ok(
        await client.patch(
            f"{FACILITIES}/{made['id']}",
            json={"currency": "EUR"},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert switched["currency"] == "EUR"
    drawn = ok(await draw(client, ws, switched, "1000"), 201)
    locked = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={"currency": "USD"},
        headers=if_match(ws.headers(), drawn["version"]),
    )
    assert (locked.status_code, code(locked)) == (422, "currency_locked")


async def test_ac1_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    first_bank = await bank(client, ws, "First Synthetic Bank")
    second_bank = await bank(client, ws, "Second Synthetic Bank")
    ids = [
        (await make(client, ws, first_bank, kind="overdraft", name=f"Line {i}"))["id"]
        for i in range(3)
    ]
    other = await make(client, ws, second_bank, kind="trade_loan")
    everything = ok(await client.get(FACILITIES, headers=ws.headers()))
    assert len(everything["items"]) == 4
    assert everything["items"][0]["id"] == other["id"]  # newest first
    by_bank = ok(await client.get(FACILITIES, params={"bank_id": first_bank}, headers=ws.headers()))
    assert {i["id"] for i in by_bank["items"]} == set(ids)
    by_kind = ok(await client.get(FACILITIES, params={"kind": "trade_loan"}, headers=ws.headers()))
    assert [i["id"] for i in by_kind["items"]] == [other["id"]]
    page = ok(await client.get(FACILITIES, params={"limit": 3}, headers=ws.headers()))
    assert len(page["items"]) == 3
    assert page["next_cursor"]
    rest = ok(
        await client.get(
            FACILITIES, params={"limit": 3, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None
    assert {i["id"] for i in page["items"]} | {i["id"] for i in rest["items"]} == {
        *ids,
        other["id"],
    }


async def test_ac1_unknown_facility_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    missing = uuid.uuid4()
    assert (await client.get(f"{FACILITIES}/{missing}", headers=ws.headers())).status_code == 404
    r = await client.post(
        f"{FACILITIES}/{missing}/drawdowns",
        json={"amount": "1", "drawn_on": "2026-12-03"},
        headers=ws.headers(),
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- AC2


async def test_ac2_drawdown_defaults_and_math(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws)
    cust = await customer(client, ws)
    ship = await shipment(client, ws, cust, None)
    r = await draw(client, ws, made, "120000", shipment_id=ship["id"], reference="EXP-0418")
    drawn = ok(r, 201)
    assert r.headers["ETag"] == 'W/"2"'
    assert drawn["drawn_amount"] == "120000.0000"
    assert drawn["available_amount"] == "380000.0000"
    assert drawn["utilised_pct"] == "24.00"
    [d] = drawn["drawdowns"]
    assert d["due_on"] == "2027-06-01"  # 3 Dec 2026 + the 180-day tenor
    assert d["status"] == "outstanding"
    assert d["days_to_due"] == 180
    assert (d["amount"], d["currency"]) == ("120000.0000", "USD")
    assert (d["shipment_id"], d["reference"], d["repaid_on"]) == (ship["id"], "EXP-0418", None)
    assert d["facility_id"] == made["id"]
    # The due timer is scheduled for the due date.
    [timer] = await _timers(ws, d["id"])
    assert timer.kind == "facility_drawdown_due"
    assert timer.status == "pending"
    assert timer.dedupe_key == f"facility_drawdown:{d['id']}:due"
    assert timer.due_at == datetime(2027, 6, 1, 0, 0, tzinfo=UTC)  # 00:00 (UTC workspace)
    [_, created] = await _events(ws, made["id"])
    assert created.type == "facility_drawdown.created"
    assert created.payload["drawdown_id"] == d["id"]
    assert created.payload["excess"] is False
    assert "120000" not in str(created.payload)
    # The read agrees.
    assert (await _get(client, ws, made))["drawn_amount"] == "120000.0000"


async def test_ac2_second_drawdown_adds_up_and_a_given_due_date_wins(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    ok(await draw(client, ws, made, "100000.25"), 201)
    two = ok(await draw(client, ws, made, "50000", due_on="2027-01-15"), 201)
    assert two["drawn_amount"] == "150000.2500"
    assert two["available_amount"] == "349999.7500"
    assert two["utilised_pct"] == "30.00"
    assert [d["due_on"] for d in two["drawdowns"]] == ["2027-06-01", "2027-01-15"]


async def test_ac2_without_a_tenor_there_is_no_due_date_and_no_timer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws, tenor_days=None, kind="overdraft")
    drawn = ok(await draw(client, ws, made, "10"), 201)
    [d] = drawn["drawdowns"]
    assert (d["due_on"], d["days_to_due"]) == (None, None)
    assert await _timers(ws, d["id"]) == []


async def test_ac2_links_to_a_bill_and_checks_what_it_links(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    cust = await customer(client, ws)
    ship = await shipment(client, ws, cust, None)
    sub = await create_submission(client, ws, await bank(client, ws), [ship["id"]])
    drawn = ok(await draw(client, ws, made, "1000", bank_submission_id=sub["id"]), 201)
    assert drawn["drawdowns"][0]["bank_submission_id"] == sub["id"]
    ghost_ship = await draw(client, ws, made, "1000", shipment_id=str(uuid.uuid4()))
    assert (ghost_ship.status_code, code(ghost_ship)) == (422, "shipment_not_found")
    ghost_sub = await draw(client, ws, made, "1000", bank_submission_id=str(uuid.uuid4()))
    assert (ghost_sub.status_code, code(ghost_sub)) == (422, "bank_submission_not_found")


async def test_ac2_input_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws)
    early = await draw(client, ws, made, "10", due_on="2026-12-01")
    assert (early.status_code, code(early)) == (422, "due_before_drawn")
    precise = await draw(client, ws, made, "10.00001")
    assert precise.status_code == 422
    dust = await draw(client, ws, made, "10.005")
    assert (dust.status_code, code(dust)) == (422, "amount_precision")
    zero = await draw(client, ws, made, "0")
    assert zero.status_code == 422
    assert (await _get(client, ws, made))["drawdowns"] == []


async def test_ac2_drawdown_create_is_idempotent_and_honours_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"draw-{uuid.uuid4().hex[:8]}"}
    one = ok(await draw(client, ws, made, "1000", headers=headers), 201)
    again = ok(await draw(client, ws, made, "1000", headers=headers), 201)
    assert len(one["drawdowns"]) == len(again["drawdowns"]) == 1
    assert again["drawdowns"][0]["id"] == one["drawdowns"][0]["id"]
    assert (await _get(client, ws, made))["drawn_amount"] == "1000.0000"
    # An old ETag on the facility is refused (412).
    stale = await draw(client, ws, made, "1", headers=if_match(ws.headers(), made["version"]))
    assert stale.status_code == 412
    fresh = await draw(client, ws, made, "1", headers=if_match(ws.headers(), one["version"]))
    assert fresh.status_code == 201


async def test_ac2_concurrent_drawdowns_cannot_share_the_same_headroom(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws, limit_amount="100000")
    results = await asyncio.gather(
        draw(client, ws, made, "70000"),
        draw(client, ws, made, "70000"),
    )
    assert sorted(r.status_code for r in results) == [201, 422]
    final = await _get(client, ws, made)
    assert final["drawn_amount"] == "70000.0000"


# ---------------------------------------------------------------- AC3


async def test_ac3_limit_and_currency(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws, limit_amount="100000")
    ok(await draw(client, ws, made, "90000"), 201)
    over = await draw(client, ws, made, "10000.01")
    assert over.status_code == 422
    assert code(over) == "facility_limit_exceeded"
    assert over.json()["details"]["available"] == "10000.0000"
    assert "10,000.00" in over.json()["detail"]
    # Exactly the headroom is fine.
    full = ok(await draw(client, ws, made, "10000"), 201)
    assert (full["available_amount"], full["utilised_pct"]) == ("0.0000", "100.00")
    assert len(full["drawdowns"]) == 2
    # Another currency is refused, even when it would fit.
    other = await draw(client, ws, made, "1", currency="EUR")
    assert (other.status_code, code(other)) == (422, "drawdown_currency_mismatch")
    same = await draw(client, ws, made, "0.01", currency="usd", allow_excess=True)
    assert same.status_code == 201  # the facility's own currency, any case
    # The refusals changed nothing.
    assert (await _get(client, ws, made))["drawn_amount"] == "100000.0100"


async def test_ac3_allow_excess_is_accepted_and_audited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws, limit_amount="100000")
    ok(await draw(client, ws, made, "95000"), 201)
    r = await draw(client, ws, made, "20000", allow_excess=True)
    excess = ok(r, 201)
    assert excess["drawn_amount"] == "115000.0000"
    assert excess["available_amount"] == "0.0000"  # never negative
    assert excess["utilised_pct"] == "115.00"
    notes = [a for a in await _audit(ws, made["id"]) if "confirmed" in (a.summary or "")]
    assert len(notes) == 1
    assert "allow_excess" in notes[0].changes
    assert "5,000.00" in (notes[0].summary or "")  # what was available then
    created = await _events(ws, made["id"], "facility_drawdown.created")
    assert [e.payload["excess"] for e in created] == [False, True]
    # With nothing available, any further drawdown needs the confirmation again.
    again = await draw(client, ws, made, "1")
    assert (again.status_code, code(again)) == (422, "facility_limit_exceeded")
    # Within the limit the flag leaves no audit note.
    calm = await make(client, ws, limit_amount="100000")
    ok(await draw(client, ws, calm, "10", allow_excess=True), 201)
    assert not [a for a in await _audit(ws, calm["id"]) if "confirmed" in (a.summary or "")]


# ---------------------------------------------------------------- AC4


async def test_ac4_overdue_timer(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPERATIONS)
    made = await make(client, ws)
    drawn = ok(await draw(client, ws, made, "120000"), 201)
    [d] = drawn["drawdowns"]

    # The day before the due date it is still not overdue.
    assert await _fire(ws, datetime(2027, 5, 31, 23, 0, tzinfo=UTC)) == 0
    assert (await _get(client, ws, made))["drawdowns"][0]["status"] == "outstanding"

    at = datetime(2027, 6, 1, 0, 5, tzinfo=UTC)
    assert await _fire(ws, at) == 1
    with clock.frozen_at(at):
        after = await _get(client, ws, made)
    [od] = after["drawdowns"]
    assert od["status"] == "overdue"
    assert od["days_to_due"] == 0
    assert after["version"] == drawn["version"] + 1
    assert after["drawn_amount"] == "120000.0000"  # overdue money is still drawn
    [overdue] = await _events(ws, made["id"], "facility_drawdown.overdue")
    assert overdue.payload["drawdown_id"] == d["id"]
    assert overdue.payload["actor"] == "system"
    assert "120000" not in str(overdue.payload)

    # A deadline alert for finance (the owner and the finance member), not for operations.
    notes = [n for n in await _notes(ws, made["id"]) if n.kind == "expiry_reminder"]
    assert len(notes) == 2
    assert all("PCFC - USD" in n.title and "1 Jun 2027" in n.title for n in notes)
    assert all("120,000.00" in n.title for n in notes)
    assert (notes[0].subject_type, notes[0].subject_id) == ("bank_facility", uuid.UUID(made["id"]))
    bell = ok(await client.get(f"{API}/notifications", headers=finance))
    assert any(n["subject_id"] == made["id"] for n in bell["items"])
    quiet = ok(await client.get(f"{API}/notifications", headers=ops))
    assert not any(n.get("subject_id") == made["id"] for n in quiet["items"])

    # Delivered again (at-least-once): nothing more.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timer = (
            await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(d["id"])))
        ).scalar_one()
        job = TimerJob(
            id=timer.id,
            kind=timer.kind,
            subject_type=timer.subject_type,
            subject_id=timer.subject_id,
            due_at=timer.due_at,
            payload=dict(timer.payload),
            dedupe_key=timer.dedupe_key,
        )
        await handle_drawdown_due(ctx(ws), UnitOfWork(s), job)
    assert len(await _events(ws, made["id"], "facility_drawdown.overdue")) == 1
    assert len([n for n in await _notes(ws, made["id"]) if n.kind == "expiry_reminder"]) == 2
    assert await _fire(ws, at) == 0


async def test_ac4_repaid_before_the_due_date_raises_no_alert(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    [d] = ok(await draw(client, ws, made, "120000"), 201)["drawdowns"]
    ok(await repay(client, ws, made, d["id"]))
    [timer] = await _timers(ws, d["id"])
    assert timer.status == "cancelled"
    assert await _fire(ws, datetime(2027, 6, 5, tzinfo=UTC)) == 0
    assert await _events(ws, made["id"], "facility_drawdown.overdue") == []
    assert await _notes(ws, made["id"]) == []

    # Even a timer that fires after a repayment (a crash between steps) leaves it alone.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        job = TimerJob(
            id=uuid.uuid4(),
            kind="facility_drawdown_due",
            subject_type="facility_drawdown",
            subject_id=uuid.UUID(d["id"]),
            due_at=datetime(2027, 6, 1, 0, 0, tzinfo=UTC),
            payload={"due_on": d["due_on"]},
        )
        await handle_drawdown_due(ctx(ws), UnitOfWork(s), job)
    assert (await _get(client, ws, made))["drawdowns"][0]["status"] == "repaid"
    assert await _notes(ws, made["id"]) == []


async def test_ac4_a_moved_due_date_makes_a_stale_timer_a_no_op(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    [d] = ok(await draw(client, ws, made, "1000"), 201)["drawdowns"]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        job = TimerJob(
            id=uuid.uuid4(),
            kind="facility_drawdown_due",
            subject_type="facility_drawdown",
            subject_id=uuid.UUID(d["id"]),
            due_at=datetime(2027, 1, 1, tzinfo=UTC),
            payload={"due_on": "2027-01-01"},  # not the drawdown's date
        )
        await handle_drawdown_due(ctx(ws), UnitOfWork(s), job)
    assert (await _get(client, ws, made))["drawdowns"][0]["status"] == "outstanding"


async def test_ac4_the_handler_is_registered_and_labelled() -> None:
    from app.core import copy
    from app.services.timer_handlers import default_registry

    assert "facility_drawdown_due" in default_registry().kinds()
    assert copy.TIMER_KIND_LABELS["facility_drawdown_due"]


# ---------------------------------------------------------------- AC5


async def test_ac5_repay_and_archive(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws, limit_amount="100000")
    [first] = ok(await draw(client, ws, made, "60000"), 201)["drawdowns"]
    two = ok(await draw(client, ws, made, "30000"), 201)
    second = next(d for d in two["drawdowns"] if d["id"] != first["id"])
    assert two["available_amount"] == "10000.0000"

    # An outstanding drawdown blocks archiving (409), before the version is looked at.
    blocked = await client.delete(f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), 1))
    assert (blocked.status_code, code(blocked)) == (409, "facility_has_outstanding")
    assert blocked.json()["details"]["outstanding"] == 2

    r = await repay(client, ws, made, first["id"], "2026-12-03")
    repaid = ok(r)
    assert r.headers["ETag"] == f'W/"{two["version"] + 1}"'
    [one, other] = repaid["drawdowns"]
    assert (one["status"], one["repaid_on"], one["days_to_due"]) == ("repaid", "2026-12-03", None)
    assert other["status"] == "outstanding"
    assert repaid["drawn_amount"] == "30000.0000"
    assert repaid["available_amount"] == "70000.0000"  # restored
    assert repaid["utilised_pct"] == "30.00"
    [event] = await _events(ws, made["id"], "facility_drawdown.repaid")
    assert event.payload["drawdown_id"] == first["id"]

    # Repaying twice is a 409, even with a stale ETag (status before version).
    twice = await repay(client, ws, made, first["id"], version=1)
    assert (twice.status_code, code(twice)) == (409, "drawdown_already_repaid")
    unknown = await repay(client, ws, made, str(uuid.uuid4()))
    assert unknown.status_code == 404

    # Still one outstanding.
    still = await client.delete(
        f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), repaid["version"])
    )
    assert (still.status_code, code(still)) == (409, "facility_has_outstanding")
    assert still.json()["details"]["outstanding"] == 1

    done = ok(await repay(client, ws, made, second["id"], "2026-12-03"))
    assert (done["drawn_amount"], done["available_amount"]) == ("0.0000", "100000.0000")

    # An old ETag on the delete is a 412; the right one archives (204).
    stale = await client.delete(f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), 1))
    assert stale.status_code == 412
    nothing = await client.delete(f"{FACILITIES}/{made['id']}", headers=ws.headers())
    assert nothing.status_code == 428
    gone = await client.delete(
        f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), done["version"])
    )
    assert gone.status_code == 204
    assert (await _events(ws, made["id"], "bank_facility.archived"))[
        0
    ].type == "bank_facility.archived"

    # Archived: hidden from the list, still readable, and no longer writable.
    listed = ok(await client.get(FACILITIES, headers=ws.headers()))
    assert made["id"] not in {i["id"] for i in listed["items"]}
    with_archived = ok(
        await client.get(FACILITIES, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert made["id"] in {i["id"] for i in with_archived["items"]}
    read = await _get(client, ws, made)
    assert read["archived_at"] is not None
    for method, url, payload in (
        ("PATCH", f"{FACILITIES}/{made['id']}", {"notes": "x"}),
        ("POST", f"{FACILITIES}/{made['id']}/drawdowns", {"amount": "1", "drawn_on": "2026-12-03"}),
    ):
        r2 = await client.request(
            method, url, json=payload, headers=if_match(ws.headers(), read["version"])
        )
        assert (r2.status_code, code(r2)) == (409, "subject_archived")
    again = await client.delete(
        f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), read["version"])
    )
    assert (again.status_code, code(again)) == (409, "subject_archived")


async def test_ac5_an_overdue_drawdown_can_be_repaid_and_blocks_archiving_until_then(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await make(client, ws)
    [d] = ok(await draw(client, ws, made, "5000", due_on="2026-12-10"), 201)["drawdowns"]
    assert await _fire(ws, datetime(2026, 12, 12, tzinfo=UTC)) == 1
    over = await _get(client, ws, made)
    assert over["drawdowns"][0]["status"] == "overdue"
    blocked = await client.delete(
        f"{FACILITIES}/{made['id']}", headers=if_match(ws.headers(), over["version"])
    )
    assert (blocked.status_code, code(blocked)) == (409, "facility_has_outstanding")
    with clock.frozen_at(datetime(2026, 12, 12, 9, 0, tzinfo=UTC)):
        paid = ok(await repay(client, ws, made, d["id"], "2026-12-12"))
    assert paid["drawdowns"][0]["status"] == "repaid"
    assert paid["drawn_amount"] == "0.0000"


@pytest.mark.parametrize(
    ("repaid_on", "error"),
    [("2026-12-02", "repaid_before_drawn"), ("2026-12-25", "repaid_in_future")],
)
async def test_ac5_repayment_dates(
    client: httpx.AsyncClient, ws: Workspace, repaid_on: str, error: str
) -> None:
    made = await make(client, ws)
    [d] = ok(await draw(client, ws, made, "5000"), 201)["drawdowns"]
    r = await repay(client, ws, made, d["id"], repaid_on)
    assert (r.status_code, code(r)) == (422, error)
    assert (await _get(client, ws, made))["drawdowns"][0]["status"] == "outstanding"


async def test_ac3_a_future_draw_date_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await make(client, ws)
    r = await draw(client, ws, made, "5000", drawn_on="2026-12-25")
    assert (r.status_code, code(r)) == (422, "drawn_in_future")
    assert (await _get(client, ws, made))["drawdowns"] == []


# ---------------------------------------------------------------- AC6


async def test_ac6_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await make(client, ws)
    [d] = ok(await draw(client, ws, made, "1000"), 201)["drawdowns"]
    version = (await _get(client, ws, made))["version"]
    bank_id = made["bank_id"]

    # No finance:read, no reads.
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER, Role.PURCHASING):
        headers = await ws.add_member(role)
        assert (await client.get(FACILITIES, headers=headers)).status_code == 403, role
        assert (await client.get(f"{FACILITIES}/{made['id']}", headers=headers)).status_code == 403
        assert (
            await client.post(FACILITIES, json=body(bank_id), headers=headers)
        ).status_code == 403
        assert (await draw(client, ws, made, "1", headers=headers)).status_code == 403
    # finance:read without finance:write (admin) reads but doesn't write.
    admin = await ws.add_member(Role.ADMIN)
    assert ok(await client.get(f"{FACILITIES}/{made['id']}", headers=admin))["id"] == made["id"]
    assert (await client.post(FACILITIES, json=body(bank_id), headers=admin)).status_code == 403
    assert (await draw(client, ws, made, "1", headers=admin)).status_code == 403
    assert (
        await client.patch(
            f"{FACILITIES}/{made['id']}", json={"notes": "x"}, headers=if_match(admin, version)
        )
    ).status_code == 403
    assert (
        await client.delete(f"{FACILITIES}/{made['id']}", headers=if_match(admin, version))
    ).status_code == 403
    assert (await repay(client, ws, made, d["id"], headers=admin)).status_code == 403
    # Finance writes.
    finance = await ws.add_member(Role.FINANCE)
    assert ok(await draw(client, ws, made, "1", headers=finance), 201)["id"] == made["id"]
    assert (await client.post(FACILITIES, json=body(bank_id), headers=finance)).status_code == 201
    # Archived rows are for workspace admins only.
    denied = await client.get(FACILITIES, params={"include_archived": "true"}, headers=finance)
    assert denied.status_code == 403
    assert (
        await client.get(FACILITIES, params={"include_archived": "true"}, headers=admin)
    ).status_code == 200

    # Another workspace sees nothing of it and can't touch it (404, never 403).
    assert ok(await client.get(FACILITIES, headers=other_ws.headers()))["items"] == []
    assert (
        await client.get(f"{FACILITIES}/{made['id']}", headers=other_ws.headers())
    ).status_code == 404
    assert (await draw(client, other_ws, made, "1", headers=other_ws.headers())).status_code == 404
    assert (
        await repay(client, other_ws, made, d["id"], headers=other_ws.headers())
    ).status_code == 404
    patched = await client.patch(
        f"{FACILITIES}/{made['id']}",
        json={"notes": "x"},
        headers=if_match(other_ws.headers(), version),
    )
    assert patched.status_code == 404
    assert (
        await client.delete(
            f"{FACILITIES}/{made['id']}", headers=if_match(other_ws.headers(), version)
        )
    ).status_code == 404
    # Nor can it name our bank for its own facility.
    foreign = await client.post(FACILITIES, json=body(bank_id), headers=other_ws.headers())
    assert (foreign.status_code, code(foreign)) == (422, "bank_not_found")


async def test_ac6_rows_are_isolated_by_row_level_security(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await make(client, ws)
    ok(await draw(client, ws, made, "1000"), 201)
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        assert (
            await s.execute(select(func.count()).select_from(FacilityDrawdown))
        ).scalar_one() == 0
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (
            await s.execute(select(func.count()).select_from(FacilityDrawdown))
        ).scalar_one() == 1
