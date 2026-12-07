"""Daily caps and the anomaly hold on automatic actions (#590, ADR 0210 §5.1-5.2, ADR 0459
Part 2b): an item a policy would run on its own goes to a person as a normal pending approval when
the policy's or the workspace's daily cap is reached, or today is far above the usual. Counts are
per local day of the workspace and per tenant (RLS).

History is seeded with explicit `created_at` under the frozen clock. Items made through `propose`
get the database's own `now()`, which is after the frozen morning, so they count as "today" too.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text, update

from app.core import clock, copy
from app.core.approval_constants import (
    ApprovalRoute,
    ApprovalStatus,
    RecipientClass,
    RouteReason,
)
from app.core.config import get_settings
from app.db.session import tenant_session
from app.models.approval import Approval, AutonomyPolicy
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.schemas.approval import ProposalOutcome
from app.services import autonomy_caps
from app.services.autonomy_caps import AutonomyCaps
from tests.integration.approvals.conftest import (
    NOW,
    Recipient,
    proposal,
    propose,
    set_policy,
)
from tests.integration.autonomy.test_report_wrong import contacted, sys_ctx
from tests.integration.conftest import Workspace, WorkspaceFactory

pytestmark = pytest.mark.usefixtures("frozen")

TODAY = NOW - timedelta(hours=1)  # 08:00 UTC on Dec 1: today in UTC and in Asia/Kolkata
FWD = RecipientClass.REGULAR_FORWARDER
SUP = RecipientClass.SUPPLIER


async def set_timezone(ws: Workspace, zone: str) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE tenants SET timezone = :z WHERE id = :t"), {"z": zone, "t": ws.tenant_id}
        )


async def setup(ws: Workspace, zone: str = "UTC") -> tuple[Recipient, Recipient]:
    """A contacted forwarder and supplier, each with an `act_then_tell` reminder policy."""
    await set_timezone(ws, zone)
    forwarder = await contacted(ws)
    supplier = await contacted(ws, roles=("supplier",))
    await set_policy(ws, recipient_class=FWD)
    await set_policy(ws, recipient_class=SUP)
    return forwarder, supplier


async def policy_id(ws: Workspace, cls: RecipientClass) -> uuid.UUID:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(AutonomyPolicy.id).where(AutonomyPolicy.recipient_class == cls)
        return (await s.execute(stmt)).scalar_one()


async def set_max(ws: Workspace, cls: RecipientClass, cap: int | None) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(AutonomyPolicy)
            .where(AutonomyPolicy.recipient_class == cls)
            .values(max_auto_per_day=cap)
        )


async def set_ai_settings(
    ws: Workspace, *, daily_auto_cap: int | None = None, anomaly_hold: bool | None = None
) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await AIWorkspaceSettingsRepository(s).get_or_create_locked(
            tenant_id=ws.tenant_id, actor_id=None
        )
        if daily_auto_cap is not None:
            row.daily_auto_cap = daily_auto_cap
        if anomaly_hold is not None:
            row.anomaly_hold = anomaly_hold
        await s.flush()


async def seed_automatic(
    ws: Workspace,
    cls: RecipientClass,
    count: int,
    at: datetime,
    *,
    status: str = ApprovalStatus.APPROVED.value,
) -> None:
    """`count` approvals a policy ran on its own (no person decided), created at `at`."""
    pid = await policy_id(ws, cls)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        for i in range(count):
            s.add(
                Approval(
                    tenant_id=ws.tenant_id,
                    automation="follow_ups",
                    action_type="send_reminder",
                    summary=f"Synthetic automatic reminder {i}",
                    payload={"subject": "SI", "body": "Synthetic"},
                    recipient_class=cls.value,
                    route=ApprovalRoute.AUTO_WITH_UNDO.value,
                    route_reason=RouteReason.POLICY_ALLOWS.value,
                    status=status,
                    autonomy_policy_id=pid,
                    decided_at=at,
                    created_at=at,
                    trigger_provenance="deterministic",
                    content_provenance="template",
                )
            )
        await s.flush()


async def seed_days(ws: Workspace, cls: RecipientClass, per_day: dict[int, int]) -> None:
    """Automatic items `per_day[n]` on the day `n` days before the frozen day, at 10:00 UTC."""
    for days_ago, n in per_day.items():
        await seed_automatic(ws, cls, n, NOW + timedelta(hours=1) - timedelta(days=days_ago))


async def automatic_count(ws: Workspace) -> int:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(func.count()).where(
            Approval.autonomy_policy_id.is_not(None), Approval.decided_by.is_(None)
        )
        return int((await s.execute(stmt)).scalar_one())


def assert_held(outcome: object, reason: RouteReason) -> None:
    assert isinstance(outcome, ProposalOutcome)
    assert outcome.route is ApprovalRoute.REQUIRE_APPROVAL
    assert outcome.route_reason is reason
    assert outcome.outbox_item_id is None
    assert outcome.approval.status is ApprovalStatus.PENDING
    assert outcome.approval.route_reason_label == copy.ROUTE_REASON_LABELS[reason.value]


def assert_automatic(outcome: object) -> None:
    assert isinstance(outcome, ProposalOutcome)
    assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO, outcome.route_reason
    assert outcome.outbox_item_id is not None


# Seven active days in the 30 before Dec 1 with median 2.
USUAL = {1: 1, 3: 2, 5: 2, 8: 3, 12: 2, 20: 1, 29: 4}


# ---------------------------------------------------------------- AC1


async def test_ac1_policy_cap_holds_21st(ws: Workspace) -> None:
    forwarder, supplier = await setup(ws)
    await set_max(ws, FWD, 20)
    await seed_automatic(ws, FWD, 20, TODAY)
    # Yesterday's items never count toward today's cap.
    await seed_automatic(ws, FWD, 5, TODAY - timedelta(days=1))

    held = await propose(ws, proposal(forwarder))
    assert_held(held, RouteReason.POLICY_DAILY_CAP)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await s.get(Approval, held.approval.id)
        assert row is not None
        assert (row.status, row.route, row.route_reason) == (
            "pending",
            "require_approval",
            "policy_daily_cap",
        )
        assert row.autonomy_policy_id is None
        assert row.outbox_item_id is None
    # A different policy that day still runs on its own.
    assert_automatic(await propose(ws, proposal(supplier)))
    # Undone items count too: with the cap at 21 and one of today's items undone, still held.
    await set_max(ws, FWD, 21)
    await seed_automatic(ws, FWD, 1, TODAY, status=ApprovalStatus.CANCELLED.value)
    assert_held(await propose(ws, proposal(forwarder)), RouteReason.POLICY_DAILY_CAP)


# ---------------------------------------------------------------- AC2


async def test_ac2_workspace_cap_and_default(
    ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    forwarder, _ = await setup(ws)
    await set_ai_settings(ws, daily_auto_cap=3)
    await seed_automatic(ws, SUP, 2, TODAY)
    await seed_automatic(ws, FWD, 1, TODAY)
    assert_held(await propose(ws, proposal(forwarder)), RouteReason.WORKSPACE_DAILY_CAP)

    # No settings row: the cap is 100.
    other = await make_workspace()
    forwarder2, _ = await setup(other)
    await seed_automatic(other, SUP, 99, TODAY)
    assert_automatic(await propose(other, proposal(forwarder2)))  # the 100th
    assert_held(await propose(other, proposal(forwarder2)), RouteReason.WORKSPACE_DAILY_CAP)
    assert await automatic_count(other) == 100


# ---------------------------------------------------------------- AC3


async def test_ac3_caps_reset_at_local_midnight(ws: Workspace) -> None:
    forwarder, _ = await setup(ws, "Asia/Kolkata")
    await set_max(ws, FWD, 20)
    # 18:00 UTC on Dec 1 is 23:30 in Kolkata: Dec 1.
    await seed_automatic(ws, FWD, 20, datetime(2026, 12, 1, 18, 0, tzinfo=UTC))
    with clock.frozen_at(datetime(2026, 12, 1, 18, 29, tzinfo=UTC)):  # 23:59 local, Dec 1
        assert_held(await propose(ws, proposal(forwarder)), RouteReason.POLICY_DAILY_CAP)
    with clock.frozen_at(datetime(2026, 12, 1, 18, 31, tzinfo=UTC)):  # 00:01 local, Dec 2
        assert_automatic(await propose(ws, proposal(forwarder)))


# ---------------------------------------------------------------- AC4


async def test_ac4_anomaly_hold_needs_7_active_days(
    ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    # Median 2 over 7 active days: 6 today runs on its own, 7 today is held.
    forwarder, _ = await setup(ws)
    await seed_days(ws, SUP, USUAL)
    await seed_automatic(ws, SUP, 6, TODAY)
    assert_automatic(await propose(ws, proposal(forwarder)))  # today now has 7
    assert_held(await propose(ws, proposal(forwarder)), RouteReason.ANOMALY_HOLD)

    # Only 6 active days in the window (the 7th is 31 days back, outside it): no anomaly hold.
    six = await make_workspace()
    forwarder6, _ = await setup(six)
    await seed_days(six, SUP, {**{k: v for k, v in USUAL.items() if k != 29}, 31: 4})
    await seed_automatic(six, SUP, 7, TODAY)
    assert_automatic(await propose(six, proposal(forwarder6)))

    # The workspace turned the anomaly hold off: only that rule is off.
    off = await make_workspace()
    forwarder_off, _ = await setup(off)
    await set_ai_settings(off, anomaly_hold=False)
    await seed_days(off, SUP, USUAL)
    await seed_automatic(off, SUP, 7, TODAY)
    assert_automatic(await propose(off, proposal(forwarder_off)))
    await set_max(off, FWD, 2)
    assert_automatic(await propose(off, proposal(forwarder_off)))
    assert_held(await propose(off, proposal(forwarder_off)), RouteReason.POLICY_DAILY_CAP)


# ---------------------------------------------------------------- AC5


async def test_ac5_other_tenant_counts_ignored(
    ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    forwarder_a, _ = await setup(ws)
    b = await make_workspace()
    forwarder_b, _ = await setup(b)
    # Tenant B: 100 automatic items today and seven usual days of 1 (median 1).
    await seed_automatic(b, SUP, 100, TODAY)
    await seed_days(b, SUP, {1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1, 7: 1})
    # Tenant A: 4 today, no history. B's rows would put A at the workspace cap and above 3x.
    await seed_automatic(ws, SUP, 4, TODAY)

    assert_automatic(await propose(ws, proposal(forwarder_a)))
    # B's own counts still hold B.
    assert_held(await propose(b, proposal(forwarder_b)), RouteReason.WORKSPACE_DAILY_CAP)


# ---------------------------------------------------------------- AC6


async def test_ac6_concurrent_proposals_take_one_slot(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarder, _ = await setup(ws)
    await set_max(ws, FWD, 20)
    await seed_automatic(ws, FWD, 19, TODAY)  # one slot left
    # Both proposals reach the cap check before either counts, on their own sessions; only the
    # advisory lock then makes the second wait for the first to commit.
    barrier = asyncio.Barrier(2)
    real = AutonomyCaps.hold_reason

    async def together(
        self: AutonomyCaps, policy: AutonomyPolicy, now: datetime
    ) -> RouteReason | None:
        await asyncio.wait_for(barrier.wait(), timeout=30)
        return await real(self, policy, now)

    monkeypatch.setattr(autonomy_caps.AutonomyCaps, "hold_reason", together)

    first, second = await asyncio.gather(
        propose(ws, proposal(forwarder)), propose(ws, proposal(forwarder))
    )
    routes = sorted([first.route_reason.value, second.route_reason.value])
    assert routes == ["policy_allows", "policy_daily_cap"]
    assert sorted([first.route.value, second.route.value]) == [
        "auto_with_undo",
        "require_approval",
    ]
    assert await automatic_count(ws) == 20


# ---------------------------------------------------------------- AC7


async def test_ac7_non_automatic_routes_unchanged(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarder, _ = await setup(ws)
    customer = await contacted(ws, roles=("customer",))
    calls: list[uuid.UUID] = []
    real = AutonomyCaps.hold_reason

    async def spy(self: AutonomyCaps, policy: AutonomyPolicy, now: datetime) -> RouteReason | None:
        calls.append(policy.id)
        return await real(self, policy, now)

    monkeypatch.setattr(autonomy_caps.AutonomyCaps, "hold_reason", spy)
    # Caps reached for the forwarder policy: still, routes for a person keep their own reason
    # and run no count.
    await set_max(ws, FWD, 1)
    await seed_automatic(ws, FWD, 1, TODAY)
    flagged = await propose(ws, proposal(forwarder, risk_flags=["untrusted_context"]))
    assert flagged.route_reason is RouteReason.RISK_FLAGS
    no_policy = await propose(ws, proposal(customer))
    assert no_policy.route is ApprovalRoute.REQUIRE_APPROVAL
    assert no_policy.route_reason is RouteReason.NO_POLICY
    ai_text = await propose(ws, proposal(forwarder, content_provenance="ai_text"))
    assert ai_text.route_reason is RouteReason.AI_FREE_TEXT
    assert calls == []
    # Only an automatic route runs the check.
    held = await propose(ws, proposal(forwarder))
    assert_held(held, RouteReason.POLICY_DAILY_CAP)
    assert calls == [await policy_id(ws, FWD)]

    # With AI off, a person approves the held item and it is sent as before; caps don't apply
    # to people's decisions.
    off = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert off.status_code == 200, off.text
    monkeypatch.setenv("AI_ENABLED", "false")
    get_settings.cache_clear()
    try:
        for approval_id in (held.approval.id, no_policy.approval.id):
            r = await client.post(
                f"/api/v1/approvals/{approval_id}/approve", json={}, headers=ws.headers()
            )
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "approved"
            assert r.json()["outbox_item_id"] is not None
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert len(calls) == 1
    assert await automatic_count(ws) == 1
