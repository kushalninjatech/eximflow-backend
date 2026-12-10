"""The credit policy drives the Early access grant (#741 with #707, ADR 0760): the monthly cycle
grants the workspace's effective grant and honours its roll-over; a lowered grant or a roll-over
change waits for the next cycle; a raised grant tops the current month up once with the
difference (`grant:early_access:<YYYY-MM>:topup`); a grant of 0 skips with `no_grant`.

The platform default is global: these tests run on a database of their own (`private_stack`) and
remove the setting after each test."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_credit_policy import (
    CREDIT_POLICY_KEY,
    DEFAULT_CREDIT_POLICY,
    policy_to_setting,
)
from app.core.ai_credits import ZERO, CreditEntryKind
from app.db.session import system_session, tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.repositories.ai_credit_policy import AICreditPolicyRepository
from app.repositories.platform_settings import PlatformSettingsRepository
from tests.integration.ai_credits.support import account, balance, credit, entries, sys_ctx
from tests.integration.ai_usage.support import set_zone
from tests.integration.billing.support import cycle, subscription
from tests.integration.conftest import PrivateStack, Workspace

D = Decimal
IST = ZoneInfo("Asia/Kolkata")
JOINED = datetime(2027, 1, 20, 10, 0, tzinfo=IST)
MID_MONTH = datetime(2027, 1, 25, 9, 7, tzinfo=IST)
NEXT_MONTH = datetime(2027, 2, 1, 0, 7, tzinfo=IST)


@pytest.fixture
def api_sessions(private_stack: PrivateStack) -> async_sessionmaker[AsyncSession]:
    """Every workspace of this module on the private database."""
    return private_stack.api_sessions


@pytest.fixture(autouse=True)
async def _no_platform_default(private_stack: PrivateStack) -> AsyncIterator[None]:
    yield
    async with private_stack.owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM platform_settings WHERE key = 'ai_credit_policy'"))


async def _platform(ws: Workspace, **fields: object) -> None:
    """Set the platform default (what `PUT /ops/v1/credits/policy` stores)."""
    value = {**policy_to_setting(DEFAULT_CREDIT_POLICY), **fields}
    async with system_session(ws.sessions) as s:
        await PlatformSettingsRepository(s).set(CREDIT_POLICY_KEY, value, None)


async def _override(ws: Workspace, **fields: object) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        repo = AICreditPolicyRepository(s)
        row = await repo.override(lock=True) or AICreditPolicyOverride(tenant_id=ws.tenant_id)
        for name, value in fields.items():
            setattr(row, name, value)
        await repo.upsert(row)


async def _grants(ws: Workspace) -> list[tuple[str, Decimal]]:
    return [(g.source_key, g.amount) for g in await entries(ws, CreditEntryKind.GRANT)]


async def _joined_ist(ws: Workspace) -> None:
    await set_zone(ws, "Asia/Kolkata")
    first = await cycle(ws, JOINED)
    assert first.created_subscription


async def test_cycle_uses_effective_grant_and_rollover(ws: Workspace, other_ws: Workspace) -> None:
    await _platform(ws, monthly_grant="2000")
    await _override(ws, monthly_grant=D(500), rollover=True)  # A
    for w in (ws, other_ws):
        await _joined_ist(w)
        await credit(w, CreditEntryKind.ADJUSTMENT, "-100", reason="Synthetic usage")
    assert await _grants(ws) == [("grant:early_access:2027-01", D(500))]
    assert await _grants(other_ws) == [("grant:early_access:2027-01", D(2000))]

    a = await cycle(ws, NEXT_MONTH)
    b = await cycle(other_ws, NEXT_MONTH)
    # A rolls its 400 over; B's unused 1,900 lapses.
    assert (a.granted, a.expired) == (D(500), ZERO)
    assert (b.granted, b.expired) == (D(2000), D(1900))
    assert await entries(ws, CreditEntryKind.EXPIRY) == []
    row_a, row_b = await account(ws), await account(other_ws)
    assert row_a is not None
    assert row_b is not None
    assert (row_a.balance, row_a.cycle_credited) == (D(900), D(900))
    assert (row_b.balance, row_b.cycle_credited) == (D(2000), D(2000))
    assert (await _grants(ws))[-1] == ("grant:early_access:2027-02", D(500))
    assert (await _grants(other_ws))[-1] == ("grant:early_access:2027-02", D(2000))


async def test_change_mid_month_waits_for_next_cycle(ws: Workspace) -> None:
    await _joined_ist(ws)
    await credit(ws, CreditEntryKind.ADJUSTMENT, "-300", reason="Synthetic usage")
    # Mid-month: a lower grant and roll-over on.
    await _platform(ws, monthly_grant="1000", rollover=True)
    for hour in (9, 10):
        same = await cycle(ws, MID_MONTH.replace(hour=hour))
        assert (same.granted, same.expired, same.skipped) == (ZERO, ZERO, None)
    assert await _grants(ws) == [("grant:early_access:2027-01", D(1500))]
    assert await balance(ws) == D(1200)
    # The next cycle uses both: 1,000 granted, the 1,200 rolled over.
    feb = await cycle(ws, NEXT_MONTH)
    assert (feb.granted, feb.expired) == (D(1000), ZERO)
    assert await balance(ws) == D(2200)
    assert await _grants(ws) == [
        ("grant:early_access:2027-01", D(1500)),
        ("grant:early_access:2027-02", D(1000)),
    ]


async def test_raise_mid_month_posts_the_difference(ws: Workspace) -> None:
    await _joined_ist(ws)
    await credit(ws, CreditEntryKind.ADJUSTMENT, "-1400", reason="Synthetic usage")
    await _override(ws, monthly_grant=D(2500))
    raised = await cycle(ws, MID_MONTH)
    assert (raised.granted, raised.expired, raised.created_subscription) == (D(1000), ZERO, False)
    grants = await entries(ws, CreditEntryKind.GRANT)
    assert [(g.source_key, g.amount) for g in grants] == [
        ("grant:early_access:2027-01", D(1500)),  # never re-posted or changed
        ("grant:early_access:2027-01:topup", D(1000)),
    ]
    assert grants[1].actor_type == "system"
    assert grants[1].reason == "Early access monthly credits (raised this month)"
    row = await account(ws)
    assert row is not None
    assert (row.balance, row.cycle_credited) == (D(1100), D(2500))
    assert row.cycle_started_at == datetime(2027, 1, 1, tzinfo=IST)
    # Re-runs post nothing; a second raise in the same month waits for the next cycle.
    await _override(ws, monthly_grant=D(3000))
    again = await cycle(ws, MID_MONTH.replace(hour=11))
    assert again.granted == ZERO
    assert len(await entries(ws, CreditEntryKind.GRANT)) == 2
    feb = await cycle(ws, NEXT_MONTH)
    assert (feb.granted, feb.expired) == (D(3000), D(1100))
    assert (await _grants(ws))[-1] == ("grant:early_access:2027-02", D(3000))


async def test_raise_after_zero_grant_posts_the_grant(ws: Workspace) -> None:
    # Joined while the grant was 0 (skipped "no_grant", this month's period kept), then the
    # operator raises it mid-month: the month is topped up now, not next month.
    await _platform(ws, monthly_grant="0")
    await set_zone(ws, "Asia/Kolkata")
    first = await cycle(ws, JOINED)
    assert (first.skipped, first.created_subscription) == ("no_grant", True)
    assert await account(ws) is None
    sub = await subscription(ws)
    assert sub is not None
    assert sub.current_period_start == datetime(2027, 1, 1, tzinfo=IST)
    await _platform(ws, monthly_grant="1500")
    raised = await cycle(ws, MID_MONTH)
    assert raised.granted == D(1500)
    assert await _grants(ws) == [("grant:early_access:2027-01:topup", D(1500))]
    row = await account(ws)
    assert row is not None
    assert (row.balance, row.cycle_credited) == (D(1500), D(1500))


async def test_zero_grant_skips(ws: Workspace, other_ws: Workspace) -> None:
    # The platform default 0: every workspace skips.
    await _platform(ws, monthly_grant="0")
    result = await cycle(ws)
    assert (result.skipped, result.granted) == ("no_grant", ZERO)
    assert await account(ws) is None
    assert await entries(ws) == []
    # A workspace override of 0 under the default 1,500: only that workspace skips.
    await _platform(ws, monthly_grant="1500")
    await _override(other_ws, monthly_grant=D(0))
    skipped = await cycle(other_ws)
    assert skipped.skipped == "no_grant"
    assert await account(other_ws) is None
    later = await cycle(other_ws)
    assert later.granted == ZERO
    assert await entries(other_ws) == []
