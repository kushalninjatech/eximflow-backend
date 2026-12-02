"""Follow-ups in shadow mode (ADR 0212), end to end with the timer dispatcher.

A cut-off reminder fires: the deterministic reminder task is created as always, and the chase
runs its real code in a dry run. No follow-up, step, task of its own, approval or outbox item
survives; the reminder it would have proposed is one shadow run per item (its first reminder),
compared with the chaser the person then sent the forwarder themselves.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.shadow import ShadowJob
from app.db.session import tenant_session
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.compose.support import world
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

# 08:00 UTC = 13:30 in Mumbai (the forwarder's zone): working hours.
SI_AT = datetime(2031, 3, 8, 8, 0, tzinfo=UTC)
ETD = datetime(2031, 3, 12, 8, 0, tzinfo=UTC)
FIRST = SI_AT - timedelta(hours=48)


async def fire(ws: Workspace, at: datetime) -> None:
    with clock.frozen_at(at):
        report = await TimerDispatchService(ws.sessions).fire_due(sys_ctx(ws), now=at)
    assert report.failed == 0, report


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def event_counts(ws: Workspace) -> dict[str, int]:
    rows = await sql(ws, "SELECT type, count(*) FROM domain_events GROUP BY type")
    return {t: int(n) for t, n in rows}


async def test_a_cutoff_chase_in_shadow_is_measured_never_proposed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, owner_id=ws.owner_id, etd=ETD, si_cutoff=SI_AT)
    await set_mode(client, ws, "follow_ups", "shadow")
    before = await effects(ws)
    events_before = await event_counts(ws)

    await fire(ws, FIRST)

    after = await effects(ws)
    # The cut-off reminder task is deterministic and stays; nothing of Follow-ups does.
    assert after["tasks"] == before["tasks"] + 1
    assert {k: v for k, v in after.items() if k != "tasks"} == {
        k: v for k, v in before.items() if k != "tasks"
    }
    tasks = await sql(ws, "SELECT source FROM tasks WHERE shipment_id = :id", id=w.shipment["id"])
    assert "ai" not in {t[0] for t in tasks}
    events = await event_counts(ws)
    new_types = {t for t, n in events.items() if n > events_before.get(t, 0)}
    assert not {e for e in new_types if e.startswith(("follow_up.", "approval."))}
    page = await client.get("/api/v1/follow-ups", headers=ws.headers())
    assert page.json()["items"] == []

    shadow = await runs(ws, ShadowJob.FOLLOW_UPS)
    [cutoff] = [r for r in shadow if r.context["kind"] == "cutoff"]
    assert cutoff.created_at == FIRST
    assert cutoff.action_type == "send_reminder"
    assert cutoff.subject_type == "shipment"
    assert str(cutoff.subject_id) == w.shipment["id"]
    assert cutoff.context["party_id"] == w.forwarder
    assert cutoff.context["arrival"] == "milestone"
    assert cutoff.output["route"] == "require_approval"
    assert cutoff.output["payload"]["body"].startswith("Dear Anna,")

    # The next reminder for the same cut-off is not a new measurement (first reminder only).
    await fire(ws, SI_AT - timedelta(hours=24))
    again = [r for r in await runs(ws, ShadowJob.FOLLOW_UPS) if r.context["kind"] == "cutoff"]
    assert len(again) == 1

    # The person chases the forwarder themselves, an hour after the AI would have.
    sent = await client.post(
        "/api/v1/messages",
        json={
            "subject_type": "shipment",
            "subject_id": w.shipment["id"],
            "channel": "email",
            "party_id": w.forwarder,
            "contact_ids": [w.contacts["anna"]],
            "subject": "SI cut-off",
            "body": "Dear Anna, please send the shipping instructions today. Regards",
            "confirm_first_contact": True,
        },
        headers=ws.headers(),
    )
    assert sent.status_code == 201, sent.text
    await sql(
        ws,
        "UPDATE approvals SET created_at = :at WHERE id = :id",
        at=FIRST + timedelta(hours=1),
        id=sent.json()["approval_id"],
    )

    await compare_and_rollup(ws, FIRST + timedelta(hours=2))
    got = {m.shadow_run_id: m for m in await matches(ws, ShadowJob.FOLLOW_UPS)}
    assert got[cutoff.id].verdict == "match"
    row = await accuracy_of(
        client, ws, ShadowJob.FOLLOW_UPS, **{"from": "2031-03-01", "to": "2031-03-31"}
    )
    [reminders] = [s for s in row["slices"] if s["action_type"] == "send_reminder"]
    assert reminders["match_rate"]["n"] >= 1
    assert reminders["match_rate"]["successes"] >= 1


async def test_follow_ups_off_records_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    await world(client, ws, owner_id=ws.owner_id, etd=ETD, si_cutoff=SI_AT)
    await set_mode(client, ws, "follow_ups", "off")
    await fire(ws, FIRST)
    assert await runs(ws) == []
    assert (await effects(ws))["follow_ups"] == 0


async def test_a_missed_promise_in_shadow_is_marked_overdue_and_its_chase_measured(
    ws: Workspace,
) -> None:
    """Smart inbox on, Follow-ups in shadow: the overdue promise is shown as with Follow-ups off,
    and the chase it would have started is one shadow run keyed on the commitment."""
    from sqlalchemy import select

    from app.core.ai_features import AIFeature, AIMode
    from app.core.intake_constants import CommitmentStatus
    from app.models.follow_up import FollowUp
    from tests.ai_switches import set_mode as store_mode
    from tests.integration.intake.support import make_env
    from tests.integration.intake.test_intake_timers import promised, registry

    env = await make_env(ws)
    check_at = await promised(env)
    await store_mode(ws.sessions, ws.tenant_id, AIMode.SHADOW, AIFeature.FOLLOW_UPS)
    before = await effects(ws)
    with clock.frozen_at(check_at):
        report = await TimerDispatchService(ws.sessions, registry(env)).fire_due(
            env.ctx, now=clock.now()
        )
    assert report.fired == 1
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.OVERDUE.value
    assert await env.approvals() == []
    async with tenant_session(env.ctx, ws.sessions) as s:
        assert (await s.execute(select(FollowUp))).scalars().all() == []
    assert {k: v for k, v in (await effects(ws)).items()} == before
    [run] = await runs(ws, ShadowJob.FOLLOW_UPS)
    assert run.context["kind"] == "commitment"
    assert run.context["arrival"] == "commitment"
    assert run.context["commitment_id"] == str(commitment.id)
    assert run.action_type == "send_reminder"
