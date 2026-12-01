"""Live tracking's buyer updates in shadow mode (ADR 0212), end to end on the real database.

The carrier reports a departure. With Live tracking in shadow the events are stored and shown (as
with it off) and the automations run in a dry run: no milestone, track move, task, alert, approval
or outbox item survives. The buyer update it would have drafted is a shadow run, compared with the
update the person then sent the buyer themselves.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core.shadow import ShadowJob
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shadow.support import (
    accuracy_of,
    compare_and_rollup,
    effects,
    matches,
    runs,
    set_mode,
    sys_ctx,
)
from tests.integration.tracking.support import (
    activate,
    event,
    ingest,
    registry,
    seed_shipment,
    subscribe,
)

T = datetime(2031, 3, 3, 8, 0, tzinfo=UTC)
SAILED = T + timedelta(days=5, hours=2)


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def test_a_departure_in_shadow_drafts_nothing_and_is_compared_with_the_persons_update(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    await set_mode(client, ws, "live_tracking", "shadow")
    before = await effects(ws)
    [(ops_before, etd_before)] = await sql(
        ws, "SELECT ops_state, etd FROM shipments WHERE id = :id", id=s.id
    )

    report = await ingest(ws, sub.id, [event("DEPA", SAILED)], at=SAILED + timedelta(hours=1))

    # The event is stored and shown; nothing was applied, alerted or drafted.
    assert report.new_events == 1
    assert (report.alerts, report.drafts, report.transitions) == ([], 0, [])
    assert await effects(ws) == before
    assert await sql(ws, "SELECT ops_state, etd FROM shipments WHERE id = :id", id=s.id) == [
        (ops_before, etd_before)
    ]
    events = {r[0] for r in await sql(ws, "SELECT type FROM domain_events")}
    assert "tracking.alert" not in events
    shown = await client.get(f"/api/v1/shipments/{s.id}/tracking", headers=ws.headers())
    assert shown.status_code == 200, shown.text
    assert len(shown.json()["events"]) == 1

    [run] = await runs(ws, ShadowJob.BUYER_UPDATES)
    assert run.action_type == "send_buyer_update"
    assert run.subject_id == s.id
    assert run.created_at == SAILED + timedelta(hours=1)
    assert run.context["recipient_party_id"] == str(s.customer_id)
    assert run.output["summary"] == f"Shipment {s.ref}: sailed"
    assert run.output["route"] == "require_approval"

    # The same snapshot again adds nothing (no new events, no new run).
    await ingest(ws, sub.id, [event("DEPA", SAILED)], at=SAILED + timedelta(hours=2))
    assert len(await runs(ws, ShadowJob.BUYER_UPDATES)) == 1

    # The person tells the buyer themselves, three hours later.
    [(contact_id,)] = await sql(ws, "SELECT id FROM contacts WHERE party_id = :p", p=s.customer_id)
    sent = await client.post(
        "/api/v1/messages",
        json={
            "subject_type": "shipment",
            "subject_id": str(s.id),
            "channel": "email",
            "party_id": str(s.customer_id),
            "contact_ids": [str(contact_id)],
            "subject": f"{s.ref} has sailed",
            "body": "Dear buyer, your shipment has sailed. Regards",
            "confirm_first_contact": True,
        },
        headers=ws.headers(),
    )
    assert sent.status_code == 201, sent.text
    await sql(
        ws,
        "UPDATE approvals SET created_at = :at WHERE id = :id",
        at=SAILED + timedelta(hours=4),
        id=sent.json()["approval_id"],
    )
    await compare_and_rollup(ws, SAILED + timedelta(hours=5))
    [m] = await matches(ws, ShadowJob.BUYER_UPDATES)
    assert m.verdict == "match"
    assert m.action_type == "send_buyer_update"
    row = await accuracy_of(
        client, ws, ShadowJob.BUYER_UPDATES, **{"from": "2031-03-01", "to": "2031-03-31"}
    )
    assert row["match_rate"]["n"] == 1
    assert row["match_rate"]["successes"] == 1
    [update] = row["slices"]
    assert update["action_type"] == "send_buyer_update"


async def test_silence_after_a_shadow_update_counts_against_the_ai(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    await set_mode(client, ws, "live_tracking", "shadow")
    await ingest(ws, sub.id, [event("DEPA", SAILED)], at=SAILED + timedelta(hours=1))
    await compare_and_rollup(ws, SAILED + timedelta(days=4))
    [m] = await matches(ws, ShadowJob.BUYER_UPDATES)
    assert m.verdict == "false_positive"


async def test_live_tracking_off_records_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    await set_mode(client, ws, "live_tracking", "off")
    report = await ingest(ws, sub.id, [event("DEPA", SAILED)], at=SAILED + timedelta(hours=1))
    assert report.new_events == 1
    assert await runs(ws) == []
