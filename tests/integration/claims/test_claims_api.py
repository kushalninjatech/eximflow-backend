"""Claims over HTTP (ADR 0378, CLM-01/02): recording a claim with its reference, counterparty,
base-currency amount and deadlines; direction and currency rules; the status workflow and the
claim's timeline; filters and paging; time-bar reminders; amounts hidden from people who may not
see margins; archive; tenant isolation (RLS on both tables) and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.claim import Claim, ClaimEvent
from app.models.payments import Invoice
from app.repositories.unit_of_work import UnitOfWork
from app.services.claim_timers import handle_claim_time_bar
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob
from tests.integration.claims.support import (
    CLAIMS,
    a_shipment,
    body,
    buyer,
    code,
    create,
    filed,
    move,
    patch,
    tasks,
    timeline,
    timers,
    usd_inr,
    walk,
)
from tests.integration.conftest import Workspace
from tests.integration.insurance.test_insurance_policies_api import URL as POLICIES
from tests.integration.insurance.test_insurance_policies_api import marine, marine_terms
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, if_match, ok, post, receivable


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01 10:00 UTC
        yield


def at(day: int, hour: int = 0, minute: int = 5) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


# ---------------------------------------------------------------- AC1


async def test_ac1_record_a_received_quality_claim_for_a_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await buyer(client, ws)
    ship = await a_shipment(client, ws, party_id)
    await usd_inr(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"clm-{uuid.uuid4().hex[:8]}"}
    payload = body(
        counterparty={"party_id": party_id, "name": "Typed name, ignored", "role": "buyer"},
        shipment_id=ship["id"],
    )
    r = await client.post(CLAIMS, json=payload, headers=headers)
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["ref"] == "CLM/26-27/0001"
    assert (made["status"], made["status_label"], made["version"]) == ("draft", "Draft", 1)
    assert (made["kind"], made["direction"]) == ("quality", "received")
    # The counterparty comes from the party.
    cp = made["counterparty"]
    assert cp["party_id"] == party_id
    assert cp["name"].startswith("Nordhafen Handel ")
    assert cp["name"] != "Typed name, ignored"
    assert (cp["country"], cp["role"]) == ("DE", "buyer")
    assert made["buyer_name"] == cp["name"]
    assert (made["shipment_id"], made["shipment_ref"]) == (ship["id"], ship["ref"])
    # Money: one currency, the base amount at the newest rate within 30 days.
    assert made["claimed"] == {"amount": "4800.0000", "currency": "USD"}
    assert made["fx_rate"] == "84.120000"
    assert made["claimed_base"] == {"amount": "403776.0000", "currency": "INR"}
    assert made["recovered"] == {"amount": "0.0000", "currency": "USD"}
    assert made["net"] == {"amount": "0.0000", "currency": "USD"}
    assert (made["assessed"], made["agreed"], made["settled"]) == (None, None, None)
    assert made["amounts_visible"] is True
    # Deadlines: discovered + 30 days, which is the time bar.
    assert (made["discovered_on"], made["notified_on"]) == ("2026-11-25", "2026-11-26")
    assert made["notice_due_on"] == "2026-12-25"
    assert made["time_bar"] == "2026-12-25"
    assert made["suit_due_on"] is None
    # Owner: the person who recorded it.
    assert made["owner_id"] == str(ws.owner_id)
    assert made["owner_name"] == "Synthetic Owner"
    assert (made["evidence_count"], made["settlement_pending"]) == (0, False)
    assert (made["recoveries"], made["evidence"], made["settlement"]) == ([], [], None)
    assert [(e["kind"], e["by_name"]) for e in made["events"]] == [("created", "Synthetic Owner")]

    # Idempotent: the same key answers the same claim, nothing new is numbered.
    again = ok(await client.post(CLAIMS, json=payload, headers=headers), 201)
    assert (again["id"], again["ref"]) == (made["id"], made["ref"])
    listed = ok(await client.get(CLAIMS, headers=ws.headers()))
    assert [c["id"] for c in listed["items"]] == [made["id"]]
    got = await client.get(f"{CLAIMS}/{made['id']}", headers=ws.headers())
    assert ok(got)["ref"] == made["ref"]
    assert got.headers["ETag"] == 'W/"1"'

    # The reminders are armed; the event carries no amounts.
    assert [(t.kind, t.dedupe_key, t.due_at, t.status) for t in await timers(ws, made["id"])] == [
        ("claim.time_bar", f"claim:{made['id']}:time_bar_7d:2026-12-25", at(18, 0, 0), "pending"),
        ("claim.time_bar", f"claim:{made['id']}:time_bar_1d:2026-12-25", at(24, 0, 0), "pending"),
    ]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert [e.type for e in events] == ["claim.created"]
    assert events[0].payload["ref"] == made["ref"]
    assert not {"claimed", "amount", "claimed_amount"} & set(events[0].payload)


async def test_ac1_trade_by_number_and_buyer_from_the_trade(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws)
    made = ok(
        await client.post(
            CLAIMS,
            json=filed(
                invoice_ref=rec.invoice["ref"].lower(),
                sales_order_ref=rec.so["ref"],
                buyer_name="ignored",
            ),
            headers=ws.headers(),
        ),
        201,
    )
    assert (made["invoice_id"], made["invoice_ref"]) == (rec.invoice["id"], rec.invoice["ref"])
    assert (made["sales_order_id"], made["sales_order_ref"]) == (rec.so["id"], rec.so["ref"])
    # A filed claim names the trade's buyer for context.
    assert made["buyer_name"] is not None
    assert made["buyer_name"].startswith("Rhein Chemie")
    assert made["counterparty"]["name"] == "Synthetic Ocean Lines"

    r = await client.post(CLAIMS, json=body(invoice_ref="INV-26-0042"), headers=ws.headers())
    assert (r.status_code, code(r)) == (404, "invoice_not_found")
    # A cancelled invoice isn't found by its number (as archived shipments and orders aren't).
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Invoice)
            .where(Invoice.id == uuid.UUID(rec.invoice["id"]))
            .values(status="cancelled", cancel_reason="Raised in error")
        )
    r = await client.post(CLAIMS, json=filed(invoice_ref=rec.invoice["ref"]), headers=ws.headers())
    assert (r.status_code, code(r)) == (404, "invoice_not_found")


async def test_ac1_without_a_rate_the_base_amount_is_null_and_a_base_currency_claim_is_its_own(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    usd = await create(client, ws)
    assert (usd["fx_rate"], usd["claimed_base"]) == (None, None)
    inr = await create(client, ws, claimed={"amount": "1250.5", "currency": "INR"})
    assert inr["claimed_base"] == {"amount": "1250.5000", "currency": "INR"}
    entered = await create(client, ws, fx_rate="83.5")
    assert (entered["fx_rate"], entered["claimed_base"]["amount"]) == ("83.500000", "400800.0000")


async def test_ac1_notice_days_from_the_marine_policy(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    policy = await post(client, POLICIES, marine(marine=marine_terms(notice_days=3)), ws.headers())
    made = await create(client, ws, policy_id=policy["id"])
    assert made["policy_no"] == "MOC-2026-001"
    assert made["notice_due_on"] == "2026-11-28"
    assert made["time_bar"] == "2026-11-28"
    # The time bar has passed: nothing to arm.
    assert await timers(ws, made["id"]) == []
    # A carrier suit deadline entered by a person; the nearest still wins.
    other = await create(client, ws, suit_due_on="2026-12-20")
    assert (other["notice_due_on"], other["time_bar"]) == ("2026-12-25", "2026-12-20")
    r = await client.post(CLAIMS, json=body(policy_id=str(uuid.uuid4())), headers=ws.headers())
    assert (r.status_code, code(r)) == (404, "policy_not_found")


# ---------------------------------------------------------------- AC2


@pytest.mark.parametrize("kind", ["transit_damage", "credit_insurance"])
async def test_ac2_transit_and_credit_claims_are_filed_only(
    client: httpx.AsyncClient, ws: Workspace, kind: str
) -> None:
    r = await client.post(CLAIMS, json=body(kind=kind), headers=ws.headers())
    assert (r.status_code, code(r)) == (422, "claim_direction")
    ok(
        await client.post(CLAIMS, json=body(kind=kind, direction="filed"), headers=ws.headers()),
        201,
    )


async def test_ac2_one_currency_per_claim(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await create(client, ws)
    for changes in (
        {"assessed": {"amount": "3900", "currency": "EUR"}},
        {"agreed": {"amount": "3900", "currency": "EUR"}},
        {
            "survey": {
                "surveyor": "Synthetic Surveyors",
                "assessed_loss": {"amount": "3900", "currency": "EUR"},
            }
        },
    ):
        r = await patch(client, ws, made, changes)
        assert (r.status_code, code(r)) == (422, "claim_currency"), changes
    good = ok(
        await patch(
            client,
            ws,
            made,
            {
                "assessed": {"amount": "3900", "currency": "USD"},
                "agreed": {"amount": "3500", "currency": "usd"},
            },
        )
    )
    assert good["assessed"] == {"amount": "3900.0000", "currency": "USD"}
    assert good["agreed"] == {"amount": "3500.0000", "currency": "USD"}
    # Changing the claimed currency while amounts stay in the old one is refused too.
    r = await patch(client, ws, good, {"claimed": {"amount": "4400", "currency": "EUR"}})
    assert (r.status_code, code(r)) == (422, "claim_currency")


@pytest.mark.parametrize(
    ("changes", "status", "error"),
    [
        ({"claimed": {"amount": "100", "currency": "XYZ"}}, 422, "claim_currency"),
        ({"claimed": {"amount": "100.5", "currency": "JPY"}}, 422, "amount_precision"),
        ({"claimed": {"amount": "0", "currency": "USD"}}, 422, "claimed_required"),
        ({"discovered_on": "2026-12-05"}, 422, "claim_dates"),
        ({"incident_date": "2026-11-26", "discovered_on": "2026-11-20"}, 422, "claim_dates"),
        ({"counterparty": {"role": "buyer"}}, 422, "counterparty_required"),
        (
            {"counterparty": {"party_id": str(uuid.uuid4()), "role": "buyer"}},
            404,
            "party_not_found",
        ),
        ({"shipment_id": str(uuid.uuid4())}, 404, "shipment_not_found"),
        ({"owner_id": str(uuid.uuid4())}, 404, "owner_not_found"),
    ],
)
async def test_ac2_create_validation_codes(
    client: httpx.AsyncClient, ws: Workspace, changes: dict[str, Any], status: int, error: str
) -> None:
    r = await client.post(CLAIMS, json=body(**changes), headers=ws.headers())
    assert (r.status_code, code(r)) == (status, error)


# ---------------------------------------------------------------- AC3


async def test_ac3_workflow_records_a_timeline_row_per_move(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await create(client, ws)
    agreed = await walk(client, ws, made, ["lodged", "surveying", "negotiating", "agreed"])
    assert (agreed["status"], agreed["version"]) == ("agreed", 5)
    moves = [(e["kind"], e["from"], e["to"]) for e in agreed["events"]]
    assert moves == [
        ("created", None, None),
        ("status", "draft", "lodged"),
        ("status", "lodged", "surveying"),
        ("status", "surveying", "negotiating"),
        ("status", "negotiating", "agreed"),
    ]
    rows = await timeline(ws, made["id"])
    assert [(r.kind, r.from_status, r.to_status) for r in rows][1:] == moves[1:]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        types = (
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert sorted(types) == ["claim.created"] + ["claim.status_changed"] * 4

    # Settled only through the settlement.
    r = await move(client, ws, agreed, "settled")
    assert (r.status_code, code(r)) == (422, "use_settlement")
    # Not in the table: 409, even with a stale ETag (status before version).
    r = await move(client, ws, agreed, "lodged")
    assert (r.status_code, code(r)) == (409, "invalid_transition")
    r = await move(client, ws, agreed, "surveying", version=1)
    assert (r.status_code, code(r)) == (409, "invalid_transition")
    # Allowed but stale: 412.
    assert (await move(client, ws, agreed, "negotiating", version=1)).status_code == 412


async def test_ac3_rejecting_and_withdrawing_need_a_reason(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await walk(client, ws, await create(client, ws), ["lodged"])
    for to in ("rejected", "withdrawn"):
        for reason in (None, "too short"):
            r = await move(client, ws, made, to, reason)
            assert (r.status_code, code(r)) == (422, "reason_required"), (to, reason)
    rejected = ok(
        await move(client, ws, made, "rejected", "Moisture within the contract tolerance")
    )
    assert rejected["rejection_reason"] == "Moisture within the contract tolerance"
    assert rejected["events"][-1]["text"] == "Moisture within the contract tolerance"
    # A rejected buyer claim is done: no deadline, no reopening, no edits.
    assert rejected["time_bar"] is None
    r = await move(client, ws, rejected, "negotiating", "Buyer sent a new lab report")
    assert (r.status_code, code(r)) == (409, "invalid_transition")
    r = await patch(client, ws, rejected, {"title": "Changed"})
    assert (r.status_code, code(r)) == (409, "claim_closed")
    assert all(t.status == "cancelled" for t in await timers(ws, made["id"]))

    withdrawn = ok(
        await move(client, ws, await create(client, ws), "withdrawn", "Buyer dropped the claim")
    )
    assert (withdrawn["status"], withdrawn["withdrawal_reason"]) == (
        "withdrawn",
        "Buyer dropped the claim",
    )
    r = await move(client, ws, withdrawn, "lodged")
    assert (r.status_code, code(r)) == (409, "invalid_transition")


async def test_ac3_a_rejected_claim_we_filed_can_be_disputed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = ok(await client.post(CLAIMS, json=filed(), headers=ws.headers()), 201)
    lodged = await walk(client, ws, made, ["lodged"])
    rejected = ok(await move(client, ws, lodged, "rejected", "Carrier cites packing defects"))
    # Still disputable: the time bar stays.
    assert rejected["time_bar"] == "2026-12-25"
    r = await move(client, ws, rejected, "negotiating")
    assert (r.status_code, code(r)) == (422, "reason_required")
    reopened = ok(await move(client, ws, rejected, "negotiating", "Survey shows stowage damage"))
    assert reopened["status"] == "negotiating"
    # The rejection no longer stands; its reason stays on the timeline.
    assert reopened["rejection_reason"] is None
    assert [e["text"] for e in reopened["events"]][-2:] == [
        "Carrier cites packing defects",
        "Survey shows stowage damage",
    ]


# ---------------------------------------------------------------- edits


async def test_patch_edits_with_if_match_and_records_the_timeline(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await create(client, ws)
    r = await patch(
        client,
        ws,
        made,
        {
            "title": "Moisture 14.2% vs 12% max",
            "root_cause": "packing",
            "quantity_affected": {"value": "2.5", "unit": "MT"},
            "survey": {
                "surveyor": "Synthetic Surveyors Ltd",
                "inspected_on": "2026-11-28",
                "assessed_loss": {"amount": "3900", "currency": "USD"},
            },
        },
    )
    changed = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert changed["title"] == "Moisture 14.2% vs 12% max"
    assert changed["root_cause"] == "packing"
    assert changed["quantity_affected"] == {"value": "2.5000", "unit": "MT"}
    assert changed["survey"]["surveyor"] == "Synthetic Surveyors Ltd"
    assert changed["survey"]["assessed_loss"] == {"amount": "3900.0000", "currency": "USD"}
    kinds = [(e["kind"], e["text"]) for e in changed["events"]]
    assert ("survey", "Survey updated") in kinds
    edit = next(t for k, t in kinds if k == "edit")
    assert "title" in edit
    assert "root cause" in edit
    # Nothing changed: no new version.
    same = ok(await patch(client, ws, changed, {"title": "Moisture 14.2% vs 12% max"}))
    assert same["version"] == 2
    # Stale ETag.
    assert (await patch(client, ws, made, {"title": "Again"})).status_code == 412
    # Moving the discovery date moves the notice deadline.
    moved = ok(await patch(client, ws, changed, {"discovered_on": "2026-11-28"}))
    assert (moved["notice_due_on"], moved["time_bar"]) == ("2026-12-28", "2026-12-28")
    r = await patch(client, ws, moved, {"title": None})
    assert r.status_code == 422

    # A received claim's audit entries withhold the amounts; a filed claim's keep them.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        logs = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.subject_id == uuid.UUID(made["id"]))
                    .order_by(AuditLog.id)
                )
            )
            .scalars()
            .all()
        )
    assert logs[0].changes["claimed_amount"] == {"changed": True}
    assert logs[1].changes["survey"] == {"changed": True}
    theirs = ok(await client.post(CLAIMS, json=filed(), headers=ws.headers()), 201)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        log = (
            await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(theirs["id"])))
        ).scalar_one()
    assert log.changes["claimed_amount"] == {"from": None, "to": "4800"}


async def test_a_claim_is_a_record_with_comments(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await create(client, ws)
    note = {"subject_type": "claim", "subject_id": made["id"], "body": "Asked for lab report"}
    ok(await client.post(f"{API}/comments", json=note, headers=ws.headers()), 201)
    assert (
        await client.post(f"{API}/comments", json=note, headers=other_ws.headers())
    ).status_code == 404


# ---------------------------------------------------------------- AC5


async def test_ac5_filters_search_and_cursor_paging(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await buyer(client, ws, "Baltic Foods")
    ship = await a_shipment(client, ws, party_id)
    a = await create(
        client,
        ws,
        title="Short weight on arrival",
        kind="quantity",
        counterparty={"party_id": party_id, "role": "buyer"},
        shipment_id=ship["id"],
    )
    b = ok(await client.post(CLAIMS, json=filed(), headers=ws.headers()), 201)
    c = await create(client, ws, title="Mould in two bags")
    withdrawn = ok(await move(client, ws, c, "withdrawn", "Resolved with a discount"))

    def ids(r: httpx.Response) -> list[str]:
        return [x["id"] for x in ok(r)["items"]]

    async def get(query: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return await client.get(f"{CLAIMS}?{query}", headers=headers or ws.headers())

    assert ids(await get("")) == [c["id"], b["id"], a["id"]]
    assert ids(await get("kind=quantity")) == [a["id"]]
    assert ids(await get("direction=filed")) == [b["id"]]
    assert ids(await get("status=withdrawn")) == [c["id"]]
    assert ids(await get("status=lodged&status=withdrawn")) == [c["id"]]
    assert ids(await get("status=draft&status=withdrawn&direction=received")) == [
        c["id"],
        a["id"],
    ]
    assert ids(await get("open=true")) == [b["id"], a["id"]]
    assert ids(await get("open=false")) == [withdrawn["id"]]
    assert ids(await get(f"party_id={party_id}")) == [a["id"]]
    assert ids(await get(f"shipment_id={ship['id']}")) == [a["id"]]
    assert ids(await get("q=short%20WEIGHT")) == [a["id"]]
    assert ids(await get("q=ocean")) == [b["id"]]
    assert ids(await get(f"q={a['ref']}")) == [a["id"]]
    assert ids(await get("q=100%25")) == []

    first = ok(await get("limit=2"))
    assert [x["id"] for x in first["items"]] == [c["id"], b["id"]]
    assert first["next_cursor"]
    second = ok(await get(f"limit=2&cursor={first['next_cursor']}"))
    assert [x["id"] for x in second["items"]] == [a["id"]]
    assert second["next_cursor"] is None

    # Archived claims are left out unless an admin asks.
    archived = await client.delete(f"{CLAIMS}/{c['id']}", headers=if_match(ws.headers(), 2))
    assert archived.status_code == 204
    assert c["id"] not in ids(await get(""))
    assert c["id"] in ids(await get("include_archived=true"))
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await get("include_archived=true", ops)).status_code == 403


# ---------------------------------------------------------------- AC6


async def test_ac6_reminders_fire_once_before_the_time_bar_and_rearm_when_dates_move(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await create(client, ws)
    service = TimerDispatchService(ws.sessions)
    with clock.frozen_at(at(17, 23, 0)):
        assert (await service.fire_due(ctx(ws), now=at(17, 23, 0))).fired == 0
    with clock.frozen_at(at(18)):
        assert (await service.fire_due(ctx(ws), now=at(18))).fired == 1
        assert (await service.fire_due(ctx(ws), now=at(18))).fired == 0
    [task] = await tasks(ws, made["id"])
    assert task.record_type == "claim"
    assert task.assignee_user_id == ws.owner_id
    assert task.title == f"Claim {made['ref']}: time bar on 25 Dec 2026 (7 days left)"
    assert task.due_at == at(25, 0, 0)

    # A redelivered reminder adds nothing; a stale one does nothing.
    fired = (await timers(ws, made["id"]))[0]
    job = TimerJob(
        id=fired.id,
        kind=fired.kind,
        subject_type=fired.subject_type,
        subject_id=fired.subject_id,
        due_at=fired.due_at,
        payload=dict(fired.payload),
        dedupe_key=fired.dedupe_key,
    )
    stale = TimerJob(
        id=uuid.uuid4(),
        kind=fired.kind,
        subject_type=fired.subject_type,
        subject_id=fired.subject_id,
        due_at=fired.due_at,
        payload={"time_bar": "2026-12-31", "days": 7},
        dedupe_key=f"claim:{made['id']}:time_bar_7d:2026-12-31",
    )
    for j in (job, stale):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await handle_claim_time_bar(ctx(ws), UnitOfWork(s), j)
    assert len(await tasks(ws, made["id"])) == 1

    # The discovery date moves: the pending reminder for the old date is cancelled, new ones arm.
    with clock.frozen_at(at(19, 9)):
        moved = ok(await patch(client, ws, made, {"discovered_on": "2026-11-28"}))
    assert moved["time_bar"] == "2026-12-28"
    assert [(t.dedupe_key, t.status) for t in await timers(ws, made["id"])] == [
        (f"claim:{made['id']}:time_bar_7d:2026-12-25", "fired"),
        (f"claim:{made['id']}:time_bar_7d:2026-12-28", "pending"),
        (f"claim:{made['id']}:time_bar_1d:2026-12-25", "cancelled"),
        (f"claim:{made['id']}:time_bar_1d:2026-12-28", "pending"),
    ]
    with clock.frozen_at(at(24)):
        assert (await service.fire_due(ctx(ws), now=at(24))).fired == 1
    assert len(await tasks(ws, made["id"])) == 2

    # Closing the claim cancels what is left.
    with clock.frozen_at(at(25, 9)):
        ok(await move(client, ws, moved, "withdrawn", "Settled informally, no claim"))
    with clock.frozen_at(at(27, 1)):
        assert (await service.fire_due(ctx(ws), now=at(27, 1))).fired == 0
    assert len(await tasks(ws, made["id"])) == 2


# ---------------------------------------------------------------- AC7


async def test_ac7_received_amounts_follow_the_margin_rule(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await usd_inr(client, ws)
    received = await create(client, ws, fx_rate="84")
    changes = {
        "assessed": {"amount": "3900", "currency": "USD"},
        "survey": {
            "surveyor": "S. Surveyor",
            "assessed_loss": {"amount": "3900", "currency": "USD"},
        },
    }
    received = ok(await patch(client, ws, received, changes))
    theirs = ok(await client.post(CLAIMS, json=filed(), headers=ws.headers()), 201)
    viewer = await ws.add_member(Role.VIEWER)
    seen = ok(await client.get(f"{CLAIMS}/{received['id']}", headers=viewer))
    assert seen["amounts_visible"] is False
    for name in ("claimed", "assessed", "agreed", "recovered", "net", "claimed_base", "fx_rate"):
        assert seen[name] is None, name
    assert seen["survey"]["assessed_loss"] is None
    assert seen["survey"]["surveyor"] == "S. Surveyor"
    assert (seen["currency"], seen["title"]) == ("USD", received["title"])
    # Claims we filed are not a margin matter.
    open_ = ok(await client.get(f"{CLAIMS}/{theirs['id']}", headers=viewer))
    assert open_["amounts_visible"] is True
    assert open_["claimed"] == {"amount": "4800.0000", "currency": "USD"}
    listed = {c["id"]: c for c in ok(await client.get(CLAIMS, headers=viewer))["items"]}
    assert listed[received["id"]]["claimed"] is None
    # Finance reads amounts but doesn't write claims.
    finance = await ws.add_member(Role.FINANCE)
    assert ok(await client.get(f"{CLAIMS}/{received['id']}", headers=finance))["claimed"] == {
        "amount": "4800.0000",
        "currency": "USD",
    }
    # Operations (trade:write) see and write.
    ops = await ws.add_member(Role.OPERATIONS)
    assert ok(await client.get(f"{CLAIMS}/{received['id']}", headers=ops))["amounts_visible"]
    ok(await client.post(CLAIMS, json=body(), headers=ops), 201)

    url = f"{CLAIMS}/{received['id']}"
    for headers in (viewer, finance):
        assert (await client.post(CLAIMS, json=body(), headers=headers)).status_code == 403
        assert (await patch(client, ws, received, {"title": "x"}, headers)).status_code == 403
        assert (await move(client, ws, received, "lodged", headers=headers)).status_code == 403
        assert (await client.delete(url, headers=if_match(headers, 1))).status_code == 403


# ---------------------------------------------------------------- archive


async def test_archive_drafts_and_closed_claims_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await create(client, ws)
    url = f"{CLAIMS}/{draft['id']}"
    assert (await client.delete(url, headers=if_match(ws.headers(), 9))).status_code == 412
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 204
    shown = ok(await client.get(url, headers=ws.headers()))
    assert shown["archived_at"] is not None
    assert shown["time_bar"] is None
    assert all(t.status == "cancelled" for t in await timers(ws, draft["id"]))
    r = await client.delete(url, headers=if_match(ws.headers(), 2))
    assert (r.status_code, code(r)) == (409, "subject_archived")
    r = await patch(client, ws, shown, {"title": "x"})
    assert (r.status_code, code(r)) == (409, "subject_archived")

    lodged = await walk(client, ws, await create(client, ws), ["lodged"])
    r = await client.delete(f"{CLAIMS}/{lodged['id']}", headers=if_match(ws.headers(), 1))
    # In progress: withdraw first (even with a stale ETag).
    assert (r.status_code, code(r)) == (409, "claim_in_use")

    settled = await create(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            update(Claim).where(Claim.id == uuid.UUID(settled["id"])).values(status="settled")
        )
    r = await client.delete(f"{CLAIMS}/{settled['id']}", headers=if_match(ws.headers(), 1))
    assert (r.status_code, code(r)) == (409, "claim_in_use")
    r = await patch(client, ws, settled, {"title": "x"})
    assert (r.status_code, code(r)) == (409, "claim_closed")

    withdrawn = ok(await move(client, ws, lodged, "withdrawn", "Buyer accepted our report"))
    assert (
        await client.delete(f"{CLAIMS}/{withdrawn['id']}", headers=if_match(ws.headers(), 3))
    ).status_code == 204


# ---------------------------------------------------------------- AC8


async def test_ac8_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    party_id = await buyer(client, ws)
    ship = await a_shipment(client, ws, party_id)
    rec = await receivable(client, ws)
    made = await create(client, ws, shipment_id=ship["id"])
    url = f"{CLAIMS}/{made['id']}"
    other = other_ws.headers()
    assert (await client.get(url, headers=other)).status_code == 404
    assert (await patch(client, other_ws, made, {"title": "x"})).status_code == 404
    assert (await move(client, other_ws, made, "lodged")).status_code == 404
    assert (await client.delete(url, headers=if_match(other, 1))).status_code == 404
    assert ok(await client.get(CLAIMS, headers=other))["items"] == []
    assert ok(await client.get(f"{CLAIMS}?group_by=status", headers=other))["groups"] == []

    # Another workspace's records are not found when linked on create.
    for link, error in (
        ({"shipment_id": ship["id"]}, "shipment_not_found"),
        ({"invoice_id": rec.invoice["id"]}, "invoice_not_found"),
        ({"sales_order_id": rec.so["id"]}, "sales_order_not_found"),
        ({"counterparty": {"party_id": party_id, "role": "buyer"}}, "party_not_found"),
        ({"owner_id": str(ws.owner_id)}, "owner_not_found"),
    ):
        r = await client.post(CLAIMS, json=body(**link), headers=other)
        assert (r.status_code, code(r)) == (404, error), link
    # Each workspace numbers its own claims.
    theirs = await create(client, other_ws)
    assert theirs["ref"] == "CLM/2026/0001"
    assert ok(await client.get(url, headers=ws.headers()))["status"] == "draft"


async def test_ac8_rls_on_both_tables(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await create(client, ws)
    for model in (Claim, ClaimEvent):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() >= 1
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            s.add(
                ClaimEvent(
                    tenant_id=ws.tenant_id,
                    claim_id=uuid.UUID(made["id"]),
                    kind="edit",
                    text="cross-tenant",
                )
            )


async def test_permissions_unknown_claim_and_bad_input(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    missing = f"{CLAIMS}/{uuid.uuid4()}"
    r = await client.get(missing, headers=ws.headers())
    assert (r.status_code, code(r)) == (404, "not_found")
    assert (await client.get(f"{CLAIMS}?group_by=owner", headers=ws.headers())).status_code == 422
    assert (await client.get(f"{CLAIMS}?limit=500", headers=ws.headers())).status_code == 422
    assert (await client.get(CLAIMS)).status_code == 401


async def test_the_owner_is_a_member_who_can_edit_claims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The time-bar reminders become the owner's tasks, so the owner holds `trade:write`."""
    viewer = await ws.add_member(Role.VIEWER, name="Vera Viewer")
    ops = await ws.add_member(Role.OPERATIONS, name="Otto Operations")
    viewer_id = ok(await client.get(f"{API}/me", headers=viewer))["user_id"]
    ops_id = ok(await client.get(f"{API}/me", headers=ops))["user_id"]

    r = await client.post(CLAIMS, json=body(owner_id=viewer_id), headers=ws.headers())
    assert (r.status_code, code(r)) == (422, "owner_cannot_write")
    made = ok(await client.post(CLAIMS, json=body(owner_id=ops_id), headers=ws.headers()), 201)
    assert made["owner_id"] == ops_id
    r = await patch(client, ws, made, {"owner_id": viewer_id})
    assert (r.status_code, code(r)) == (422, "owner_cannot_write")
