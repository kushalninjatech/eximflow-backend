"""The subscription lifecycle on real Postgres (#187): provisioning starts the default plan's trial
when a paid plan is configured, the billing timers fire through the dispatcher and are
idempotent, a plan change applies its allowances, and one workspace never touches another."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.config import get_settings
from app.core.exceptions import ConflictError, UnprocessableError
from app.db.session import tenant_session
from app.models.ai_usage import AIUsageAllowance
from app.models.outbox import Timer
from app.schemas.billing import SubscriptionRead
from app.services.billing.subscriptions import (
    GRACE_END_TIMER,
    PERIOD_END_TIMER,
    TRIAL_END_TIMER,
    SubscriptionService,
)
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import default_registry
from tests.integration.ai_usage.support import set_allowance, sys_ctx
from tests.integration.billing.support import audits_of, events_of, subscription
from tests.integration.conftest import Workspace, provision_workspace

pytestmark = pytest.mark.integration
D = Decimal


@pytest.fixture
def paid_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment that sells plans: new workspaces start the Growth trial."""
    monkeypatch.setattr(get_settings(), "billing_default_plan", "growth")
    monkeypatch.setattr(get_settings(), "billing_past_due_grace_days", 14)


async def run(ws: Workspace, step: str, *args: object, **kw: object) -> SubscriptionRead:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        result: SubscriptionRead = await getattr(SubscriptionService.on(sys_ctx(ws), s), step)(
            *args, **kw
        )
        return result


async def fire(ws: Workspace, at: datetime) -> int:
    with clock.frozen_at(at):
        report = await TimerDispatchService(ws.sessions, default_registry()).fire_due(
            sys_ctx(ws), now=at
        )
    assert report.failed == 0
    return report.fired


async def timers(ws: Workspace, kind: str) -> list[Timer]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.kind == kind).order_by(Timer.due_at)
        return list((await s.execute(stmt)).scalars())


async def allowances(ws: Workspace) -> dict[str, tuple[Decimal | None, str]]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = (await s.execute(select(AIUsageAllowance))).scalars()
        return {r.meter: (r.included_quantity, r.behaviour) for r in rows}


async def trial_workspace(ws: Workspace, at: datetime) -> SubscriptionRead:
    with clock.frozen_at(at):
        return await run(ws, "ensure_trial", "growth")


# ---------------------------------------------------------------- AC1


async def test_ac1_provisioning_starts_trial(paid_default: None, ws: Workspace) -> None:
    started = clock.now()
    new = await provision_workspace(ws.sessions, early_access=True)
    sub = await subscription(new)
    assert sub is not None
    assert (sub.plan_code, sub.status, sub.currency) == ("growth", "trialing", "INR")
    assert sub.trial_ends_at is not None
    assert abs(sub.trial_ends_at - (started + timedelta(days=14))) < timedelta(minutes=5)
    [timer] = await timers(new, TRIAL_END_TIMER)
    assert (timer.due_at, timer.status, timer.subject_id) == (sub.trial_ends_at, "pending", sub.id)
    plan = await allowances(new)
    assert plan[Meter.DOCUMENT_PAGES_READ.value][0] == D(5000)
    assert len(plan) == len(Meter)
    assert len(await events_of(new, "billing.subscription.trial_started")) == 1
    # No early-access row or grant on a paid default.
    assert await events_of(new, "subscription.started") == []


async def test_default_plan_is_early_access(ws: Workspace) -> None:
    assert get_settings().billing_default_plan == "early_access"
    new = await provision_workspace(ws.sessions, early_access=True)
    sub = await subscription(new)
    assert sub is not None
    assert (sub.plan_code, sub.status) == ("early_access", "active")
    assert await timers(new, TRIAL_END_TIMER) == []


# ---------------------------------------------------------------- AC2 (on the database)


async def test_ac2_transitions_on_postgres(paid_default: None, ws: Workspace) -> None:
    now = clock.now()
    await trial_workspace(ws, now)
    end = now + timedelta(days=30)
    read = await run(ws, "activate", period_start=now, period_end=end)
    assert (read.status, read.version) == ("active", 2)
    await run(ws, "payment_failed")
    await run(ws, "payment_succeeded", period_start=now, period_end=end + timedelta(days=1))
    await run(ws, "cancel", at_period_end=False, reason="closing")
    with pytest.raises(ConflictError) as err:
        await run(ws, "activate", period_start=now, period_end=end)
    assert err.value.details is not None
    assert err.value.details["code"] == "subscription_transition_invalid"
    read = await run(ws, "reactivate", "growth")
    assert (read.status, read.version) == ("active", 6)
    names = ["trial_started", "activated", "past_due", "recovered", "cancelled", "reactivated"]
    for name in names:
        assert len(await events_of(ws, f"billing.subscription.{name}")) == 1, name
    assert len(await audits_of(ws, "workspace_subscription")) == len(names)


# ---------------------------------------------------------------- AC3, AC4, AC6


async def test_ac3_trial_end_timer(paid_default: None, ws: Workspace, other_ws: Workspace) -> None:
    now = clock.now()
    sub = await trial_workspace(ws, now)
    assert sub.trial_ends_at is not None
    day14 = sub.trial_ends_at + timedelta(seconds=1)
    assert await fire(ws, day14) >= 1
    after = await subscription(ws)
    assert after is not None
    assert after.status == "past_due"
    [grace] = await timers(ws, GRACE_END_TIMER)
    assert grace.due_at == day14 + timedelta(days=14)
    # Activated before the trial ended: the timer does nothing.
    await trial_workspace(other_ws, now)
    await run(other_ws, "activate", period_start=now, period_end=now + timedelta(days=30))
    await fire(other_ws, day14)
    other = await subscription(other_ws)
    assert other is not None
    assert other.status == "active"
    assert await events_of(other_ws, "billing.subscription.past_due") == []


async def test_ac4_grace_end_timer(paid_default: None, ws: Workspace, other_ws: Workspace) -> None:
    now = clock.now()
    for w in (ws, other_ws):
        await trial_workspace(w, now)
        await run(w, "activate", period_start=now, period_end=now + timedelta(days=30))
        with clock.frozen_at(now + timedelta(days=1)):
            await run(w, "payment_failed")
    # other_ws pays before the grace days end.
    with clock.frozen_at(now + timedelta(days=6)):
        await run(
            other_ws, "payment_succeeded", period_start=now, period_end=now + timedelta(days=60)
        )
    at = now + timedelta(days=15, seconds=1)
    assert await fire(ws, at) >= 1
    cancelled = await subscription(ws)
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert len(await events_of(ws, "billing.subscription.cancelled")) == 1
    await fire(other_ws, at)
    paid = await subscription(other_ws)
    assert paid is not None
    assert paid.status == "active"
    assert await events_of(other_ws, "billing.subscription.cancelled") == []


async def test_period_end_cancels_when_asked(paid_default: None, ws: Workspace) -> None:
    now = clock.now()
    await trial_workspace(ws, now)
    end = now + timedelta(days=30)
    await run(ws, "activate", period_start=now, period_end=end)
    await run(ws, "cancel", at_period_end=True, reason="season over")
    # The period's own timer, and the one the cancel arms (in case the first already fired).
    assert [t.due_at for t in await timers(ws, PERIOD_END_TIMER)] == [end, end]
    await fire(ws, end + timedelta(seconds=1))
    sub = await subscription(ws)
    assert sub is not None
    assert sub.status == "cancelled"


async def test_ac6_timer_idempotent(paid_default: None, ws: Workspace) -> None:
    now = clock.now()
    sub = await trial_workspace(ws, now)
    assert sub.trial_ends_at is not None
    at = sub.trial_ends_at + timedelta(seconds=1)
    await fire(ws, at)
    first = await subscription(ws)
    assert first is not None
    # Redeliver: put the fired timer back to pending and fire again.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        [timer] = (await s.execute(select(Timer).where(Timer.kind == TRIAL_END_TIMER))).scalars()
        timer.status = "pending"
    await fire(ws, at + timedelta(minutes=1))
    second = await subscription(ws)
    assert second is not None
    assert (second.status, second.version, second.past_due_since) == (
        first.status,
        first.version,
        first.past_due_since,
    )
    assert len(await events_of(ws, "billing.subscription.past_due")) == 1
    assert len(await timers(ws, GRACE_END_TIMER)) == 1


# ---------------------------------------------------------------- AC5


async def test_ac5_change_plan_applies_allowances(paid_default: None, ws: Workspace) -> None:
    await trial_workspace(ws, clock.now())
    # The workspace chose "continue" on one meter: a plan change keeps it.
    await set_allowance(ws, Meter.AI_DRAFTS, 1000, behaviour=AllowanceBehaviour.CONTINUE)
    read = await run(ws, "change_plan", "scale")
    assert read.plan_code == "scale"
    after = await allowances(ws)
    assert {m: q for m, (q, _) in after.items()} == {m.value: None for m in Meter}
    assert after[Meter.AI_DRAFTS.value][1] == "continue"
    assert after[Meter.DOCUMENT_PAGES_READ.value][1] == "pause"
    assert len(await events_of(ws, "billing.subscription.plan_changed")) == 1


async def test_ac5_price_missing(paid_default: None, ws: Workspace) -> None:
    await trial_workspace(ws, clock.now())
    with pytest.raises(UnprocessableError) as err:
        await run(ws, "change_plan", "scale", currency="EUR")
    assert err.value.details is not None
    assert err.value.details["code"] == "price_missing"
    sub = await subscription(ws)
    assert sub is not None
    assert sub.plan_code == "growth"


# ---------------------------------------------------------------- AC7


async def test_ac7_tenant_isolation(paid_default: None, ws: Workspace, other_ws: Workspace) -> None:
    now = clock.now()
    await trial_workspace(other_ws, now)
    before = await subscription(other_ws)
    other_allowances = await allowances(other_ws)
    await trial_workspace(ws, now)
    await run(ws, "change_plan", "scale")
    await run(ws, "cancel", at_period_end=False, reason="test")
    sub = await subscription(ws)
    assert sub is not None
    assert sub.status == "cancelled"
    # Only ws's own timers fire in ws's dispatch.
    await fire(ws, now + timedelta(days=40))
    after = await subscription(other_ws)
    assert before is not None
    assert after is not None
    assert (after.id, after.plan_code, after.status, after.version) == (
        before.id,
        "growth",
        "trialing",
        before.version,
    )
    assert await allowances(other_ws) == other_allowances
    assert await events_of(other_ws, "billing.subscription.cancelled") == []
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert await SubscriptionService.on(sys_ctx(ws), s).get() is not None
        rows = (await s.execute(select(Timer.tenant_id).where(Timer.kind.like("billing.%")))).all()
        assert {r[0] for r in rows} == {ws.tenant_id}
