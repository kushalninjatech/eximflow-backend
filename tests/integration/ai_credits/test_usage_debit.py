"""Usage debits through `UsageMeter.record` (ADR 0702): in the usage transaction, rolled back with
it, once per key; nothing for workspaces not on credits, free features or shadow work; never below
zero (the rest is unfunded); rate changes apply from their `effective_from` only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import Meter, usage_key
from app.core.shadow import ShadowJob, shadow_scope
from app.db.session import tenant_session
from app.models.ai_credits import AICreditAccount, AICreditEntry
from app.services.ai_credit_service import CreditLedger
from app.services.ai_usage_service import UsageMeter
from tests.integration.ai_credits.support import (
    account,
    balance,
    entries,
    grant,
    sys_ctx,
)
from tests.integration.ai_usage.support import events, new_key, record
from tests.integration.conftest import Workspace

D = Decimal
PAGES = Meter.DOCUMENT_PAGES_READ


async def test_debit_in_same_transaction(ws: Workspace) -> None:
    await grant(ws, 10)
    ctx = sys_ctx(ws)
    run = uuid.uuid4()
    key = usage_key(PAGES, "run", run)
    async with tenant_session(ctx, ws.sessions) as s:
        recorded = await UsageMeter.on(ctx, s).record(PAGES, 3, key, feature="document_reading")
        # Visible inside the usage transaction, before it commits.
        [entry] = (
            await s.execute(select(AICreditEntry).where(AICreditEntry.kind == "usage"))
        ).scalars()
        assert entry.source_key == f"usage:{key}"
        assert (await s.execute(select(AICreditAccount.balance))).scalar_one() == D(7)
    assert recorded.credits == D(3)
    [entry] = await entries(ws, CreditEntryKind.USAGE)
    assert (entry.amount, entry.balance_after, entry.unfunded) == (D(-3), D(7), D(0))
    assert (entry.meter, entry.quantity, entry.credits_per_unit) == (PAGES.value, D(3), D(1))
    assert entry.feature == "document_reading"
    assert entry.usage_event_id == recorded.event_id
    assert entry.source_key == f"usage:{key}"
    assert entry.actor_type == "system"
    assert entry.reason is None
    assert await balance(ws) == D(7)


async def test_rollback_leaves_no_debit(ws: Workspace) -> None:
    await grant(ws, 10)
    ctx = sys_ctx(ws)

    async def failing_work() -> None:
        async with tenant_session(ctx, ws.sessions) as s:
            await UsageMeter.on(ctx, s).record(PAGES, 2, new_key(PAGES))
            raise RuntimeError("the work failed")

    with pytest.raises(RuntimeError, match="the work failed"):
        await failing_work()
    assert await events(ws, PAGES) == []
    assert await entries(ws, CreditEntryKind.USAGE) == []
    assert await balance(ws) == D(10)


async def test_duplicate_key_debits_once(ws: Workspace) -> None:
    await grant(ws, 10)
    key = new_key(PAGES)
    first = await record(ws, PAGES, 3, key)
    again = await record(ws, PAGES, 3, key)
    assert (first.credits, again.credits) == (D(3), D(0))
    assert again.duplicate
    assert len(await entries(ws, CreditEntryKind.USAGE)) == 1
    assert await balance(ws) == D(7)
    # The ledger on its own is idempotent too (a redelivered debit).
    ctx = sys_ctx(ws)
    [event] = await events(ws, PAGES)
    async with tenant_session(ctx, ws.sessions) as s:
        debit = await CreditLedger.on(ctx, s).debit_usage(event)
    assert debit is not None
    assert debit.duplicate
    assert (debit.charged, debit.balance_after) == (D(3), D(7))
    assert await balance(ws) == D(7)


async def test_no_account_is_not_metered(ws: Workspace) -> None:
    recorded = await record(ws, PAGES, 4, new_key(PAGES))
    assert recorded.credits == D(0)
    assert not recorded.duplicate
    assert len(await events(ws, PAGES)) == 1
    assert await account(ws) is None
    assert await entries(ws) == []


async def test_onboarding_import_is_free(ws: Workspace) -> None:
    await grant(ws, 10)
    recorded = await record(ws, PAGES, 5, new_key(PAGES), feature="onboarding_import")
    assert recorded.credits == D(0)
    assert len(await events(ws, PAGES)) == 1  # still recorded (ADR 0214)
    assert await entries(ws, CreditEntryKind.USAGE) == []
    assert await balance(ws) == D(10)


async def test_shadow_is_free(ws: Workspace) -> None:
    await grant(ws, 10)
    with shadow_scope(ShadowJob.DOCUMENT_READING):
        recorded = await record(ws, PAGES, 5, new_key(PAGES))
    assert recorded.shadow
    assert recorded.credits == D(0)
    assert await entries(ws, CreditEntryKind.USAGE) == []
    assert await balance(ws) == D(10)


async def test_balance_stops_at_zero_with_unfunded(ws: Workspace) -> None:
    await grant(ws, "1.5")
    drafts = Meter.AI_DRAFTS
    first = await record(ws, drafts, 1, new_key(drafts))
    assert first.credits == D("1.5")
    second = await record(ws, drafts, 1, new_key(drafts))
    assert second.credits == D(0)
    usage = await entries(ws, CreditEntryKind.USAGE)
    assert [(e.amount, e.unfunded, e.balance_after) for e in usage] == [
        (D("-1.5"), D("0.5"), D(0)),
        (D(0), D(2), D(0)),
    ]
    assert await balance(ws) == D(0)


async def test_new_rate_applies_from_effective_from(
    ws: Workspace, owner_engine: AsyncEngine
) -> None:
    voice = Meter.VOICE_MINUTES
    effective = datetime(2099, 1, 1, tzinfo=UTC)
    rate_id = uuid.uuid4()
    await grant(ws, 100)
    before = await record(
        ws, voice, D("2"), new_key(voice), occurred_at=datetime(2098, 12, 31, 23, 59, tzinfo=UTC)
    )
    assert before.credits == D(2)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ai_credit_rates (id, meter, credits_per_unit, effective_from, note)"
                " VALUES (:id, :meter, 3, :at, 'Synthetic test rate')"
            ),
            {"id": rate_id, "meter": voice.value, "at": effective},
        )
    try:
        still_old = await record(
            ws, voice, D("1"), new_key(voice), occurred_at=datetime(2098, 12, 31, tzinfo=UTC)
        )
        after = await record(
            ws, voice, D("2.5"), new_key(voice), occurred_at=datetime(2099, 1, 2, tzinfo=UTC)
        )
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(text("DELETE FROM ai_credit_rates WHERE id = :id"), {"id": rate_id})
    assert still_old.credits == D(1)
    assert after.credits == D("7.5")
    usage = await entries(ws, CreditEntryKind.USAGE)
    assert [(e.credits_per_unit, e.amount) for e in usage] == [
        (D(1), D(-2)),
        (D(1), D(-1)),
        (D(3), D("-7.5")),
    ]
    assert await balance(ws) == D("89.5")
