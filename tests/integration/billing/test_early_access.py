"""The Early access plan (#707): every workspace gets the free plan and 1,500 AI credits a month,
on creation and from the hourly cycle job, once per month in its own time zone; unused credits
expire unless roll-over is on; the platform workspace and workspaces on another plan are left
alone; low and used-up notices tell no member in the default mode."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.clients.auth.base import DirectoryError
from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.ai_credits import ZERO, CreditEntryKind
from app.core.ai_usage import Meter, format_period, period_of
from app.core.constants import ActorType, Role
from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.billing import WorkspaceSubscription
from app.schemas.auth import TenantProvision
from app.services.early_access_service import (
    CYCLE_TENANT_TASK,
    EarlyAccessCycle,
    EarlyAccessService,
)
from app.services.provisioning_service import ProvisioningService
from tests.integration.ai_credits.support import (
    account,
    balance,
    credit,
    entries,
    grant,
    notifications,
)
from tests.integration.ai_usage.support import new_key, record, set_zone
from tests.integration.billing.support import audits_of, cycle, events_of, subscription
from tests.integration.conftest import Workspace, provision_workspace
from tests.integration.test_create_workspace_api import (
    URL,
    body,
    directory,
    headers,
    known,
    person,
    tenants_of,
)

__all__ = ["directory"]

D = Decimal
IST = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")
ME = "/api/v1/me"


def _wrap(ws: Workspace, tenant_id: uuid.UUID) -> Workspace:
    """Another workspace on the same database (only its id and sessions are used)."""
    return Workspace(tenant_id, uuid.uuid4(), "", "", ws.sessions)


async def _assert_on_plan_once(ws: Workspace, currency: str) -> None:
    """On `early_access` with exactly one grant of 1,500 for the current month."""
    sub = await subscription(ws)
    assert sub is not None
    assert (sub.plan_code, sub.status, sub.provider, sub.currency) == (
        "early_access",
        "active",
        "fake",
        currency,
    )
    grants = await entries(ws, CreditEntryKind.GRANT)
    assert len(grants) == 1
    assert grants[0].amount == D("1500")
    assert grants[0].source_key.startswith("grant:early_access:")
    assert grants[0].actor_type == "system"
    assert grants[0].reason == "Early access monthly credits"
    assert await balance(ws) == D("1500")
    started = await events_of(ws, "subscription.started")
    assert len(started) == 1
    assert started[0].actor_type == "system"
    assert started[0].payload == {"plan_code": "early_access", "currency": currency}
    assert len(await audits_of(ws, "workspace_subscription")) == 1


# ---------------------------------------------------------------- AC2 new workspace


async def test_creation_grants_1500(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # The app flow (ADR 0457).
    subject = person(directory)
    r = await client.post(URL, json=body(), headers=headers(subject))
    assert r.status_code == 201, r.text
    (tenant,) = await tenants_of(ws.sessions, subject)
    created = _wrap(ws, tenant.id)
    await _assert_on_plan_once(created, "HKD")
    (entry,) = await entries(created, CreditEntryKind.GRANT)
    period = format_period(period_of(clock.now(), tenant.timezone))
    assert entry.source_key == f"grant:early_access:{period}"
    row = await account(created)
    assert row is not None
    assert row.cycle_credited == D("1500")

    # Provisioning (ops, demo, the auth webhook).
    provisioned = await provision_workspace(
        ws.sessions, country="AE", currency="AED", early_access=True
    )
    await _assert_on_plan_once(provisioned, "AED")


async def test_resumed_creation_grants_once(
    client: httpx.AsyncClient, ws: Workspace, directory: FakeOrganizationDirectory
) -> None:
    # The provider is down on the first request: the claim is provisioned, then resumed.
    subject = person(directory)
    await known(ws.sessions, subject)
    key = str(uuid.uuid4())
    payload = body()
    with clock.frozen_at(clock.now()):
        directory.fail_next = DirectoryError("clerk 503", retryable=True)
        down = await client.post(URL, json=payload, headers=headers(subject, key))
        assert down.status_code == 503, down.text
        clock.advance(timedelta(seconds=61))
        done = await client.post(URL, json=payload, headers=headers(subject, key))
    assert done.status_code == 201, done.text
    again = await client.post(URL, json=payload, headers=headers(subject, key))
    assert again.status_code == 201, again.text
    (tenant,) = await tenants_of(ws.sessions, subject)
    await _assert_on_plan_once(_wrap(ws, tenant.id), "HKD")

    # Provisioning the same workspace twice (a redelivered webhook) grants once.
    tag = uuid.uuid4().hex[:10]
    data = TenantProvision(
        name=f"Synthetic Exports {tag}",
        slug=f"synthetic-{tag}",
        country="IN",
        base_currency="INR",
        external_org_id=f"org_{tag}",
        owner_email=f"owner-{tag}@example.test",
        owner_name="Synthetic Owner",
        owner_auth_provider="fake",
        owner_auth_subject=f"user_{tag}",
    )
    first, _ = await ProvisioningService(ws.sessions).provision(data)
    second, _ = await ProvisioningService(ws.sessions).provision(data)
    assert first == second
    await _assert_on_plan_once(_wrap(ws, first), "INR")


# ---------------------------------------------------------------- AC3 monthly cycle


async def _january_then_used(ws: Workspace) -> None:
    """Joined on 2027-01-20 (IST), then used 1,240.5 of the 1,500."""
    await set_zone(ws, "Asia/Kolkata")
    first = await cycle(ws, datetime(2027, 1, 20, 10, 0, tzinfo=IST))
    assert (first.granted, first.expired, first.created_subscription, first.skipped) == (
        D("1500"),
        ZERO,
        True,
        None,
    )
    await credit(ws, CreditEntryKind.ADJUSTMENT, "-1240.5", reason="Synthetic usage")
    assert await balance(ws) == D("259.5")


async def test_new_month_resets_and_grants(ws: Workspace) -> None:
    await _january_then_used(ws)
    result = await cycle(ws, datetime(2027, 2, 1, 0, 7, tzinfo=IST))
    assert (result.granted, result.expired, result.created_subscription) == (
        D("1500"),
        D("259.5"),
        False,
    )
    (expiry,) = await entries(ws, CreditEntryKind.EXPIRY)
    assert (expiry.amount, expiry.source_key, expiry.balance_after) == (
        D("-259.5"),
        "expiry:2027-02",
        ZERO,
    )
    grants = await entries(ws, CreditEntryKind.GRANT)
    assert [(g.source_key, g.amount) for g in grants] == [
        ("grant:early_access:2027-01", D("1500")),
        ("grant:early_access:2027-02", D("1500")),
    ]
    assert grants[1].balance_after == D("1500")
    row = await account(ws)
    assert row is not None
    assert row.balance == D("1500")
    assert row.cycle_credited == D("1500")
    assert row.cycle_started_at == datetime(2027, 2, 1, tzinfo=IST)
    assert row.exhausted_at is None
    sub = await subscription(ws)
    assert sub is not None
    assert sub.current_period_start == datetime(2027, 2, 1, tzinfo=IST)
    assert sub.current_period_end == datetime(2027, 3, 1, tzinfo=IST)


async def test_runs_twice_grants_once(ws: Workspace) -> None:
    await _january_then_used(ws)
    again = await cycle(ws, datetime(2027, 1, 31, 23, 7, tzinfo=IST))
    assert (again.granted, again.expired, again.created_subscription) == (ZERO, ZERO, False)
    for hour in (0, 1, 13):
        await cycle(ws, datetime(2027, 2, 1, hour, 7, tzinfo=IST))
    await cycle(ws, datetime(2027, 2, 27, 0, 7, tzinfo=IST))
    grants = await entries(ws, CreditEntryKind.GRANT)
    assert [g.source_key for g in grants] == [
        "grant:early_access:2027-01",
        "grant:early_access:2027-02",
    ]
    assert len(await entries(ws, CreditEntryKind.EXPIRY)) == 1
    assert await balance(ws) == D("1500")
    assert len(await events_of(ws, "subscription.started")) == 1
    assert len(await events_of(ws, "ai_credits.granted")) == 2


async def test_rollover_keeps_balance(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    await _january_then_used(ws)

    async def rollover(self: EarlyAccessService) -> tuple[Decimal, bool]:
        return D("1500"), True

    # #741: roll-over comes from the credit policy, no longer from `Settings.ai_credits_rollover`.
    monkeypatch.setattr(EarlyAccessService, "_policy", rollover)
    result = await cycle(ws, datetime(2027, 2, 1, 0, 7, tzinfo=IST))
    assert (result.granted, result.expired) == (D("1500"), ZERO)
    assert await entries(ws, CreditEntryKind.EXPIRY) == []
    row = await account(ws)
    assert row is not None
    assert row.balance == D("1759.5")
    assert row.cycle_credited == D("1759.5")
    assert row.cycle_started_at == datetime(2027, 2, 1, tzinfo=IST)


async def test_month_boundary_uses_workspace_time_zone(ws: Workspace, other_ws: Workspace) -> None:
    await set_zone(ws, "Asia/Kolkata")
    await set_zone(other_ws, "America/New_York")
    mid_january = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
    await cycle(ws, mid_january)
    await cycle(other_ws, mid_january)
    # 2027-01-31 20:00 UTC: already February 1st in Kolkata, still January 31st in New York.
    instant = datetime(2027, 1, 31, 20, 0, tzinfo=UTC)
    india = await cycle(ws, instant)
    usa = await cycle(other_ws, instant)
    assert india.granted == D("1500")
    assert usa.granted == ZERO
    assert [g.source_key for g in await entries(ws, CreditEntryKind.GRANT)][-1] == (
        "grant:early_access:2027-02"
    )
    assert [g.source_key for g in await entries(other_ws, CreditEntryKind.GRANT)] == [
        "grant:early_access:2027-01"
    ]
    # 2027-02-01 05:30 UTC is 00:30 in New York: its February starts.
    later = await cycle(other_ws, datetime(2027, 2, 1, 5, 30, tzinfo=UTC))
    assert later.granted == D("1500")
    row = await account(other_ws)
    assert row is not None
    assert row.cycle_started_at == datetime(2027, 2, 1, tzinfo=NY)


async def test_zone_moved_behind_utc_applies_from_the_next_period(ws: Workspace) -> None:
    # Created early on 1 February UTC: February's grant in the UTC month.
    await set_zone(ws, "UTC")
    first = await cycle(ws, datetime(2027, 2, 1, 1, 0, tzinfo=UTC))
    assert first.granted == D("1500")
    await credit(ws, CreditEntryKind.ADJUSTMENT, "-100", reason="Synthetic usage")
    # The owner moves the workspace to New York, where it is still 31 January.
    await set_zone(ws, "America/New_York")
    behind = await cycle(ws, datetime(2027, 2, 1, 2, 7, tzinfo=UTC))
    assert (behind.granted, behind.expired, behind.skipped) == (ZERO, ZERO, None)
    # February starts in New York: already granted, nothing new.
    same = await cycle(ws, datetime(2027, 2, 1, 5, 7, tzinfo=UTC))
    assert (same.granted, same.expired) == (ZERO, ZERO)
    assert await balance(ws) == D("1400")
    assert await entries(ws, CreditEntryKind.EXPIRY) == []
    # March in New York: the normal reset.
    march = await cycle(ws, datetime(2027, 3, 1, 5, 7, tzinfo=UTC))
    assert (march.granted, march.expired) == (D("1500"), D("1400"))
    assert [g.source_key for g in await entries(ws, CreditEntryKind.GRANT)] == [
        "grant:early_access:2027-02",
        "grant:early_access:2027-03",
    ]
    assert [e.source_key for e in await entries(ws, CreditEntryKind.EXPIRY)] == ["expiry:2027-03"]
    sub = await subscription(ws)
    assert sub is not None
    assert sub.current_period_start == datetime(2027, 3, 1, tzinfo=NY)
    assert sub.current_period_end == datetime(2027, 4, 1, tzinfo=NY)


async def test_joining_the_plan_keeps_an_existing_balance(ws: Workspace) -> None:
    await grant(ws, 200, reason="Credits added before the plan")
    result = await cycle(ws)
    assert (result.granted, result.expired, result.created_subscription) == (
        D("1500"),
        ZERO,
        True,
    )
    assert await entries(ws, CreditEntryKind.EXPIRY) == []
    row = await account(ws)
    assert row is not None
    assert row.balance == D("1700")
    assert row.cycle_credited == D("1700")


async def test_missing_workspace_is_skipped(ws: Workspace) -> None:
    result = await EarlyAccessCycle(ws.sessions).cycle_tenant(uuid.uuid4())
    assert (result.skipped, result.granted, result.created_subscription) == (
        "missing",
        ZERO,
        False,
    )


async def test_zero_grant_posts_nothing(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_grant(self: EarlyAccessService) -> tuple[Decimal, bool]:
        return ZERO, False

    monkeypatch.setattr(EarlyAccessService, "_policy", no_grant)
    result = await cycle(ws)
    assert result.skipped == "no_grant"
    assert result.granted == ZERO
    assert await account(ws) is None
    assert await entries(ws) == []


# ---------------------------------------------------------------- AC4 backfill


async def test_scan_backfills_existing_workspaces(ws: Workspace, other_ws: Workspace) -> None:
    assert await subscription(ws) is None
    assert await account(other_ws) is None
    job = EarlyAccessCycle(ws.sessions, max_tenants=10_000_000)
    queue = FakeTaskQueue()
    count = await job.fan_out(queue)
    assert count == len(queue.enqueued)
    enqueued = {t.ctx.tenant_id for t in queue.enqueued}
    assert {ws.tenant_id, other_ws.tenant_id} <= enqueued
    assert PLATFORM_TENANT_ID not in enqueued
    assert {t.task for t in queue.enqueued} == {CYCLE_TENANT_TASK}
    assert {t.ctx.actor_type for t in queue.enqueued} == {ActorType.SYSTEM}
    # Run only this test's workspaces (the database is shared with other tests).
    for task in queue.enqueued:
        if task.ctx.tenant_id in (ws.tenant_id, other_ws.tenant_id):
            await job.cycle_tenant(task.ctx.tenant_id)
    await _assert_on_plan_once(ws, "INR")
    await _assert_on_plan_once(other_ws, "EUR")


async def test_platform_and_other_plan_skipped(ws: Workspace) -> None:
    job = EarlyAccessCycle(ws.sessions, max_tenants=10_000_000)
    assert PLATFORM_TENANT_ID not in await job.tenant_ids()
    platform = await job.cycle_tenant(PLATFORM_TENANT_ID)
    assert platform.skipped == "platform"
    platform_ws = Workspace(PLATFORM_TENANT_ID, uuid.uuid4(), "", "", ws.sessions)
    assert await subscription(platform_ws) is None
    assert await account(platform_ws) is None

    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as s:
        s.add(
            WorkspaceSubscription(
                tenant_id=ws.tenant_id,
                plan_code="starter",
                currency="INR",
                status="active",
                provider="fake",
            )
        )
    other = await cycle(ws)
    assert other.skipped == "other_plan"
    assert other.granted == ZERO
    sub = await subscription(ws)
    assert sub is not None
    assert sub.plan_code == "starter"
    assert await account(ws) is None
    assert await events_of(ws, "subscription.started") == []


# ---------------------------------------------------------------- AC6 isolation


async def test_cycle_touches_only_its_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await cycle(ws)
    assert await subscription(other_ws) is None
    assert await account(other_ws) is None
    assert await entries(other_ws) == []
    assert await events_of(other_ws, "subscription.started") == []
    mine = (await client.get(ME, headers=ws.headers())).json()
    theirs = (await client.get(ME, headers=other_ws.headers())).json()
    assert (mine["plan_code"], mine["early_access"]) == ("early_access", True)
    assert (theirs["plan_code"], theirs["early_access"]) == (None, False)
    # A's own reads never show B's subscription (RLS), and B's cycle leaves A alone.
    await cycle(other_ws)
    assert len(await entries(ws, CreditEntryKind.GRANT)) == 1
    assert len(await entries(other_ws, CreditEntryKind.GRANT)) == 1
    sub = await subscription(ws)
    assert sub is not None
    assert sub.tenant_id == ws.tenant_id


# ---------------------------------------------------------------- amendment 5 notices


async def test_low_and_exhausted_do_not_notify_members(ws: Workspace) -> None:
    await ws.add_member(Role.ADMIN)
    await grant(ws, 100)
    meter = Meter.AI_MANAGED_RECORDS  # 10 credits each
    await record(ws, meter, 8, new_key(meter))  # 20 left: low
    await record(ws, meter, 2, new_key(meter))  # 0 left: used up
    types = [e.type for e in await events_of(ws, "ai_credits.low")] + [
        e.type for e in await events_of(ws, "ai_credits.exhausted")
    ]
    assert types == ["ai_credits.low", "ai_credits.exhausted"]
    assert await notifications(ws) == []
    # A top-up still tells the members who manage settings.
    await credit(ws, CreditEntryKind.TOP_UP, 50, reason="Asked for more")
    notes = await notifications(ws)
    assert len(notes) == 2
    assert {n.title for n in notes} == {"AI credits: credits added"}
