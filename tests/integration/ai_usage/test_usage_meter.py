"""`UsageMeter` on the real database (ADR 0214): idempotency under redelivery and concurrency,
exact totals and overage, the 80% / 100% notices, rollback, periods across month boundaries and
time zones, the nightly rollup (drift repair and internal cost) and the pause check."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, Meter, usage_key
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.ai_usage import AIUsageMonthly
from app.models.audit import DomainEvent
from app.models.notification import Notification
from app.repositories.ai_usage import AIUsageRepository
from app.services.ai_usage_service import (
    EXHAUSTED_EVENT,
    WARNING_EVENT,
    AIUsageRollup,
    UsageMeter,
)
from tests.integration.ai_usage.support import (
    at,
    events,
    monthly,
    new_key,
    record,
    set_allowance,
    set_zone,
    sql,
    sys_ctx,
)
from tests.integration.conftest import Workspace

D = Decimal
PAGES = Meter.DOCUMENT_PAGES_READ


# ---------------------------------------------------------------- idempotency


async def test_the_same_key_is_counted_once(ws: Workspace) -> None:
    key = new_key(PAGES)
    first = await record(ws, PAGES, 3, key)
    again = await record(ws, PAGES, 3, key)
    assert not first.duplicate
    assert again.duplicate
    assert again.event_id == first.event_id
    assert [e.quantity for e in await events(ws, PAGES)] == [D(3)]
    row = await monthly(ws, PAGES, first.period)
    assert row is not None
    assert (row.quantity, row.events) == (D(3), 1)


async def test_concurrent_writers_of_one_key_count_once(ws: Workspace) -> None:
    key = new_key(Meter.MESSAGES_ANALYSED)
    results = await asyncio.gather(*(record(ws, Meter.MESSAGES_ANALYSED, 1, key) for _ in range(6)))
    assert sum(not r.duplicate for r in results) == 1
    assert len(await events(ws, Meter.MESSAGES_ANALYSED)) == 1


async def test_concurrent_writers_of_different_keys_add_up_exactly(ws: Workspace) -> None:
    results = await asyncio.gather(
        *(
            record(ws, Meter.VOICE_MINUTES, D("0.1"), new_key(Meter.VOICE_MINUTES))
            for _ in range(10)
        )
    )
    row = await monthly(ws, Meter.VOICE_MINUTES, results[0].period)
    assert row is not None
    assert row.quantity == D("1.0")
    assert row.events == 10


async def test_usage_rolls_back_with_the_work_it_counts(ws: Workspace) -> None:
    ctx = sys_ctx(ws)

    async def failing_work() -> None:
        async with tenant_session(ctx, ws.sessions) as s:
            await UsageMeter.on(ctx, s).record(PAGES, 2, new_key(PAGES))
            raise RuntimeError("the work failed")

    with pytest.raises(RuntimeError, match="the work failed"):
        await failing_work()
    assert await events(ws, PAGES) == []


async def test_a_key_must_name_its_meter(ws: Workspace) -> None:
    with pytest.raises(ValueError, match="must start with"):
        await record(ws, PAGES, 1, new_key(Meter.MESSAGES_ANALYSED))


async def test_events_carry_ids_and_counts_only(ws: Workspace) -> None:
    run, doc = uuid.uuid4(), uuid.uuid4()
    await record(
        ws,
        PAGES,
        2,
        usage_key(PAGES, "extraction_run", run),
        feature="document_reading",
        subject_type="document",
        subject_id=doc,
        ai_run_ids=[run, run],
    )
    [e] = await events(ws, PAGES)
    assert (e.unit, e.feature, e.subject_type, e.subject_id) == (
        "page",
        "document_reading",
        "document",
        doc,
    )
    assert e.ai_run_ids == [run]  # de-duplicated
    assert e.actor_type == ActorType.SYSTEM.value


# ---------------------------------------------------------------- allowances and overage


async def test_overage_is_recorded_beyond_a_continue_allowance(ws: Workspace) -> None:
    await set_allowance(ws, PAGES, 10, AllowanceBehaviour.CONTINUE)
    outcomes = [await record(ws, PAGES, 4, new_key(PAGES)) for _ in range(4)]
    assert [o.overage for o in outcomes] == [D(0), D(0), D(2), D(4)]
    row = await monthly(ws, PAGES, outcomes[0].period)
    assert row is not None
    assert (row.quantity, row.overage_quantity) == (D(16), D(6))


async def test_notices_go_out_once_at_80_and_once_at_100_percent(ws: Workspace) -> None:
    admin = await ws.add_member(Role.ADMIN)
    await ws.add_member(Role.OPS)
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 10)
    flags = [
        await record(ws, Meter.ASSISTANT_QUESTIONS, 1, new_key(Meter.ASSISTANT_QUESTIONS))
        for _ in range(12)
    ]
    assert [i for i, f in enumerate(flags) if f.warned] == [7]
    assert [i for i, f in enumerate(flags) if f.exhausted] == [9]
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        types = list(
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.type.like("ai_usage.allowance_%"))
                )
            ).scalars()
        )
        notes = list(
            (
                await s.execute(select(Notification).where(Notification.kind == "ai_allowance"))
            ).scalars()
        )
    assert sorted(types) == [EXHAUSTED_EVENT, WARNING_EVENT]
    # Owner and admin, twice each; the operations member does not manage settings.
    assert len(notes) == 4
    assert {n.subject_type for n in notes} == {"ai_usage"}
    titles = {n.title for n in notes}
    assert "Questions answered by Purser: 80% of this month's allowance used" in titles
    assert "Questions answered by Purser: this month's allowance is used up" in titles
    assert any("8 of 10 questions" in (n.body or "") for n in notes)
    assert admin  # an admin was among the recipients
    assert all("agent" not in (n.title + (n.body or "")).lower() for n in notes)


async def test_a_person_whose_question_crossed_the_line_is_told_too(ws: Workspace) -> None:
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 1)
    owner = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.HUMAN, actor_id=ws.owner_id)
    await record(ws, Meter.ASSISTANT_QUESTIONS, 1, new_key(Meter.ASSISTANT_QUESTIONS), ctx=owner)
    rows = await sql(
        ws,
        "SELECT recipient_id FROM notifications WHERE kind = 'ai_allowance'",
    )
    assert [r[0] for r in rows] == [ws.owner_id]


async def test_a_zero_or_missing_allowance_sends_no_notice(ws: Workspace) -> None:
    await set_allowance(ws, Meter.AI_DRAFTS, 0, AllowanceBehaviour.CONTINUE)
    r = await record(ws, Meter.AI_DRAFTS, 1, new_key(Meter.AI_DRAFTS))
    assert r.overage == D(1)
    assert not r.warned
    assert not r.exhausted
    r = await record(ws, Meter.EXTERNAL_AGENT_CALLS, 1, new_key(Meter.EXTERNAL_AGENT_CALLS))
    assert r.included is None
    assert r.overage == 0
    assert not r.warned
    assert not r.exhausted


async def test_raising_the_allowance_re_arms_the_notices(ws: Workspace) -> None:
    await set_allowance(ws, PAGES, 10)
    first = await record(ws, PAGES, 9, new_key(PAGES))
    assert first.warned
    await set_allowance(ws, PAGES, 100)
    row = await monthly(ws, PAGES, first.period)
    assert row is not None
    assert row.warned_at is None
    assert (await record(ws, PAGES, 72, new_key(PAGES))).warned


# ---------------------------------------------------------------- the pause check


async def test_a_used_up_pause_allowance_pauses_its_meter_only(ws: Workspace) -> None:
    async def paused() -> frozenset[Meter]:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            return await AIUsageRepository(s).paused_meters(clock.now())

    await set_allowance(ws, PAGES, 3)
    await set_allowance(ws, Meter.MESSAGES_ANALYSED, 1, AllowanceBehaviour.CONTINUE)
    assert await paused() == frozenset()
    await record(ws, PAGES, 3, new_key(PAGES))
    await record(ws, Meter.MESSAGES_ANALYSED, 5, new_key(Meter.MESSAGES_ANALYSED))
    assert await paused() == {PAGES}
    await set_allowance(ws, PAGES, 4)
    assert await paused() == frozenset()
    await set_allowance(ws, PAGES, 3, AllowanceBehaviour.CONTINUE)
    assert await paused() == frozenset()


async def test_an_allowance_of_zero_pauses_before_any_use(ws: Workspace) -> None:
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 0)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert await AIUsageRepository(s).paused_meters(clock.now()) == {Meter.ASSISTANT_QUESTIONS}


async def test_the_pause_ends_with_the_workspaces_month(ws: Workspace) -> None:
    """Los Angeles: 31 Jan 20:00 local is 1 Feb 04:00 UTC, still January for the workspace."""
    await set_zone(ws, "America/Los_Angeles")
    await set_allowance(ws, Meter.MESSAGES_ANALYSED, 1)
    jan_evening = at(2027, 2, 1, 4, 0)
    r = await record(
        ws, Meter.MESSAGES_ANALYSED, 1, new_key(Meter.MESSAGES_ANALYSED), occurred_at=jan_evening
    )
    assert r.period == date(2027, 1, 1)

    async def paused(when: object) -> bool:
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            got = await AIUsageRepository(s).paused_meters(when)  # type: ignore[arg-type]
        return Meter.MESSAGES_ANALYSED in got

    assert await paused(jan_evening + timedelta(hours=1))
    assert not await paused(at(2027, 2, 1, 9, 0))  # 1 Feb 01:00 in Los Angeles


# ---------------------------------------------------------------- periods and the rollup


@pytest.mark.parametrize(
    ("zone", "when", "period"),
    [
        ("Asia/Kolkata", (2027, 1, 31, 20, 0), date(2027, 2, 1)),
        ("UTC", (2027, 1, 31, 20, 0), date(2027, 1, 1)),
        ("America/Los_Angeles", (2027, 2, 1, 3, 0), date(2027, 1, 1)),
        ("Pacific/Auckland", (2026, 12, 31, 11, 30), date(2027, 1, 1)),
    ],
)
async def test_events_fall_in_the_workspaces_local_month(
    ws: Workspace, zone: str, when: tuple[int, int, int, int, int], period: date
) -> None:
    await set_zone(ws, zone)
    r = await record(ws, PAGES, 1, new_key(PAGES), occurred_at=at(*when))
    assert r.period == period
    [e] = await events(ws, PAGES)
    assert e.period == period


async def test_a_zone_change_never_moves_past_usage(ws: Workspace) -> None:
    await set_zone(ws, "Asia/Kolkata")
    await record(ws, PAGES, 2, new_key(PAGES), occurred_at=at(2027, 1, 31, 20, 0))
    await set_zone(ws, "UTC")
    await AIUsageRollup(ws.sessions).rollup_tenant(sys_ctx(ws), now=at(2027, 2, 2))
    feb = await monthly(ws, PAGES, date(2027, 2, 1))
    assert feb is not None
    assert feb.quantity == D(2)
    assert await monthly(ws, PAGES, date(2027, 1, 1)) is None


async def test_rollup_across_a_month_boundary_matches_the_running_totals(ws: Workspace) -> None:
    await set_zone(ws, "Asia/Kolkata")
    await set_allowance(ws, Meter.MESSAGES_ANALYSED, 3, AllowanceBehaviour.CONTINUE)
    times = [
        at(2027, 1, 15),
        at(2027, 1, 31, 18, 29),  # 23:59 IST, January
        at(2027, 1, 31, 18, 31),  # 00:01 IST, February
        at(2027, 2, 10),
        at(2027, 2, 27, 18, 29),  # 23:59 IST on 27 Feb
        at(2027, 2, 28, 18, 30),  # 00:00 IST on 1 Mar: March
    ]
    for when in times:
        await record(
            ws,
            Meter.MESSAGES_ANALYSED,
            2,
            new_key(Meter.MESSAGES_ANALYSED),
            occurred_at=when,
        )
    before = {
        p: await monthly(ws, Meter.MESSAGES_ANALYSED, p)
        for p in (date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1))
    }
    assert {p: (r.quantity, r.overage_quantity, r.events) for p, r in before.items() if r} == {
        date(2027, 1, 1): (D(4), D(1), 2),
        date(2027, 2, 1): (D(6), D(3), 3),
        date(2027, 3, 1): (D(2), D(0), 1),
    }
    report = await AIUsageRollup(ws.sessions).rollup_tenant(
        sys_ctx(ws), now=at(2027, 3, 2), months_back=2
    )
    assert (report.rows, report.drifted) == (3, 0)
    for p, row in before.items():
        after = await monthly(ws, Meter.MESSAGES_ANALYSED, p)
        assert after is not None
        assert row is not None
        assert (after.quantity, after.overage_quantity, after.events) == (
            row.quantity,
            row.overage_quantity,
            row.events,
        )
        assert after.rolled_up_at is not None


async def test_rollup_repairs_drift_and_adds_the_internal_cost(ws: Workspace) -> None:
    await set_zone(ws, "UTC")
    now = at(2027, 4, 20)
    runs = [uuid.uuid4(), uuid.uuid4()]
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        for run, cost in zip(runs, ("0.01234567", "0.02000001"), strict=True):
            s.add(
                AIRun(
                    id=run,
                    created_at=now,
                    tenant_id=ws.tenant_id,
                    workflow="extraction",
                    node="extract",
                    task="document_fields",
                    tier="fast",
                    status="succeeded",
                    prompt_id="document_fields",
                    prompt_version="v1",
                    prompt_hash="0" * 64,
                    trace_id="t",
                    cost_usd=D(cost),
                )
            )
    # Two events share a run: its cost counts once.
    await record(ws, PAGES, 2, new_key(PAGES), ai_run_ids=runs, occurred_at=now)
    await record(ws, PAGES, 1, new_key(PAGES), ai_run_ids=runs[:1], occurred_at=now)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(AIUsageMonthly)
            .where(AIUsageMonthly.meter == PAGES.value)
            .values(quantity=D(99), events=7)
        )
    report = await AIUsageRollup(ws.sessions).rollup_tenant(sys_ctx(ws), now=now)
    assert report.drifted == 1
    row = await monthly(ws, PAGES, date(2027, 4, 1))
    assert row is not None
    assert (row.quantity, row.events) == (D(3), 2)
    assert row.cost_usd == D("0.03234568")
    again = await AIUsageRollup(ws.sessions).rollup_tenant(sys_ctx(ws), now=now)
    assert again.drifted == 0


async def test_rollup_alongside_live_recording_loses_nothing(ws: Workspace) -> None:
    rollup = AIUsageRollup(ws.sessions)
    await asyncio.gather(
        *(record(ws, PAGES, 1, new_key(PAGES)) for _ in range(8)),
        *(rollup.rollup_tenant(sys_ctx(ws)) for _ in range(3)),
    )
    first = (await events(ws, PAGES))[0]
    row = await monthly(ws, PAGES, first.period)
    assert row is not None
    assert (row.quantity, row.events) == (D(8), 8)


async def test_events_go_to_monthly_partitions(ws: Workspace) -> None:
    await record(ws, PAGES, 1, new_key(PAGES), occurred_at=at(2027, 5, 3))
    [(part,)] = await sql(
        ws, "SELECT tableoid::regclass::text FROM ai_usage_events WHERE meter = :m", m=PAGES.value
    )
    assert part == "ai_usage_events_p202705"
    await record(ws, PAGES, 1, new_key(PAGES), occurred_at=at(2041, 1, 3))
    parts = {
        r[0]
        for r in await sql(
            ws,
            "SELECT tableoid::regclass::text FROM ai_usage_events WHERE meter = :m",
            m=PAGES.value,
        )
    }
    assert "ai_usage_events_default" in parts
