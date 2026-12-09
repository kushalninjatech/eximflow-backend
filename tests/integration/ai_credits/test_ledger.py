"""`CreditLedger.credit` and `expire` on the real database (ADR 0702): grants open the account,
top-ups re-arm an exhausted one, new cycles reset the cycle fields, keys are idempotent, the
balance never goes below 0, amounts are validated, and expiry lapses without an exhausted notice.
Each write leaves one entry, one audit row and one event."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.core import clock
from app.core.ai_credits import CreditEntryKind
from app.core.ai_usage import Meter
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError, ConflictError
from app.db.session import tenant_session
from tests.integration.ai_credits.support import (
    account,
    audits,
    balance,
    credit,
    credit_events,
    entries,
    expire,
    grant,
    sys_ctx,
)
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace

D = Decimal


async def test_grant_opens_account_and_audits(ws: Workspace) -> None:
    assert await account(ws) is None
    at = datetime(2026, 12, 1, tzinfo=UTC)
    entry = await grant(ws, 1500, source_key="grant:early_access", reason="Early access", at=at)
    row = await account(ws)
    assert row is not None
    assert (row.balance, row.cycle_credited, row.cycle_started_at) == (D(1500), D(1500), at)
    assert (row.low_notified_at, row.exhausted_at) == (None, None)
    assert (entry.kind, entry.amount, entry.balance_after) == ("grant", D(1500), D(1500))
    assert (entry.source_key, entry.reason, entry.actor_label) == (
        "grant:early_access",
        "Early access",
        "cli",
    )
    assert entry.actor_type == "system"
    [audit] = await audits(ws)
    assert audit.action == AuditAction.CREATE.value
    assert audit.subject_id == row.id
    assert audit.summary == "AI credits: 1,500 granted"
    assert audit.changes == {
        "kind": "grant",
        "amount": "1500",
        "balance_after": "1500",
        "reason": "Early access",
    }
    [event] = await credit_events(ws)
    assert event.type == "ai_credits.granted"
    assert event.subject_type == "ai_credit_account"
    assert event.subject_id == row.id
    assert event.payload == {
        "entry_id": str(entry.id),
        "amount": "1500",
        "balance": "1500",
        "reason": "Early access",
    }


async def test_top_up_clears_exhausted(ws: Workspace) -> None:
    await grant(ws, 2)
    used = await record(ws, Meter.AI_DRAFTS, 2, new_key(Meter.AI_DRAFTS))  # 2 x 2 = 4 credits
    assert used.credits == D(2)
    row = await account(ws)
    assert row is not None
    assert row.balance == 0
    assert row.exhausted_at is not None
    entry = await credit(ws, CreditEntryKind.TOP_UP, 100, reason="Asked for more")
    row = await account(ws)
    assert row is not None
    assert (row.balance, row.cycle_credited) == (D(100), D(102))
    assert row.exhausted_at is None
    assert row.low_notified_at is None  # 100 > 20% of 102
    assert entry.kind == "top_up"
    topped = [e for e in await credit_events(ws) if e.type == "ai_credits.topped_up"]
    assert len(topped) == 1
    assert topped[0].payload["credit_request_id"] is None
    assert topped[0].payload["balance"] == "100"
    assert (await audits(ws))[-1].summary == "AI credits: 100 added"


async def test_new_cycle_resets_cycle_fields(ws: Workspace) -> None:
    first = datetime(2026, 12, 1, tzinfo=UTC)
    await grant(ws, 100, at=first)
    await record(ws, Meter.AI_MANAGED_RECORDS, 9, new_key(Meter.AI_MANAGED_RECORDS))  # 90
    row = await account(ws)
    assert row is not None
    assert row.balance == D(10)
    assert row.low_notified_at is not None
    second = datetime(2027, 1, 1, tzinfo=UTC)
    await grant(ws, 1500, new_cycle=True, at=second)
    row = await account(ws)
    assert row is not None
    assert row.cycle_started_at == second
    assert row.cycle_credited == D(1510)  # carried in + the grant
    assert row.balance == D(1510)
    assert row.low_notified_at is None
    assert row.exhausted_at is None


async def test_same_source_key_is_idempotent(ws: Workspace) -> None:
    first = await grant(ws, 50, source_key="grant:once")
    again = await grant(ws, 50, source_key="grant:once")
    assert again.id == first.id
    assert await balance(ws) == D(50)
    assert len(await entries(ws)) == 1
    assert len(await audits(ws)) == 1
    assert len(await credit_events(ws)) == 1


async def test_negative_adjustment_cannot_go_below_zero(ws: Workspace) -> None:
    await grant(ws, 10)
    with pytest.raises(ConflictError) as err:
        await credit(ws, CreditEntryKind.ADJUSTMENT, "-10.0001", reason="Correction")
    assert (err.value.details or {}).get("code") == "credits_would_go_negative"
    assert err.value.http_status == 409
    assert await balance(ws) == D(10)
    entry = await credit(ws, CreditEntryKind.ADJUSTMENT, -4, reason="Correction")
    assert (entry.kind, entry.amount, entry.balance_after) == ("adjustment", D(-4), D(6))
    row = await account(ws)
    assert row is not None
    assert row.cycle_credited == D(10)  # a negative entry is not credited
    audit = (await audits(ws))[-1]
    assert audit.action == AuditAction.UPDATE.value
    assert audit.summary == "AI credits: balance adjusted by -4"
    assert (await credit_events(ws))[-1].type == "ai_credits.adjusted"
    up = await credit(ws, CreditEntryKind.ADJUSTMENT, "2.5", reason="Goodwill")
    assert up.balance_after == D("8.5")


@pytest.mark.parametrize(
    ("kind", "amount"),
    [
        (CreditEntryKind.GRANT, "0"),
        (CreditEntryKind.GRANT, "-5"),
        (CreditEntryKind.GRANT, "1000000.0001"),
        (CreditEntryKind.TOP_UP, "0"),
        (CreditEntryKind.TOP_UP, "2000000"),
        (CreditEntryKind.TOP_UP, "1.00001"),
        (CreditEntryKind.TOP_UP, "NaN"),
        (CreditEntryKind.ADJUSTMENT, "0"),
    ],
)
async def test_invalid_amounts(ws: Workspace, kind: CreditEntryKind, amount: str) -> None:
    with pytest.raises(BadRequestError) as err:
        await credit(ws, kind, amount)
    assert (err.value.details or {}).get("code") == "credit_amount_invalid"
    assert err.value.http_status == 400
    assert await account(ws) is None
    assert await entries(ws) == []


async def test_largest_grant_is_accepted(ws: Workspace) -> None:
    entry = await grant(ws, 1_000_000)
    assert entry.balance_after == D(1_000_000)


async def test_expire_zeroes_without_exhausted_notice(ws: Workspace) -> None:
    assert await expire(ws) is None  # no account
    cycle = datetime(2026, 12, 1, tzinfo=UTC)
    await grant(ws, 1500, at=cycle)
    with clock.frozen_at(datetime(2027, 1, 1, tzinfo=UTC)):
        entry = await expire(ws, "expire:2026-12")
    assert entry is not None
    assert (entry.kind, entry.amount, entry.balance_after) == ("expiry", D(-1500), D(0))
    assert entry.created_at == datetime(2027, 1, 1, tzinfo=UTC)
    row = await account(ws)
    assert row is not None
    assert row.balance == 0
    assert row.exhausted_at is None
    assert await expire(ws, "expire:2026-12") is not None  # same key: the first entry
    assert await expire(ws) is None  # nothing left to lapse
    assert len(await entries(ws, CreditEntryKind.EXPIRY)) == 1
    types = [e.type for e in await credit_events(ws)]
    assert types == ["ai_credits.granted", "ai_credits.expired"]
    expired = (await credit_events(ws))[-1]
    assert expired.payload == {
        "entry_id": str(entry.id),
        "amount": "-1500",
        "cycle_started_at": cycle.isoformat(),
    }
    audit = (await audits(ws))[-1]
    assert audit.action == AuditAction.UPDATE.value
    assert audit.summary == "AI credits: 1,500 unused credits expired"


async def test_entries_are_append_only_for_the_app_role(ws: Workspace) -> None:
    await grant(ws, 5)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        with pytest.raises(Exception, match="permission denied"):
            await s.execute(text("UPDATE ai_credit_entries SET reason = 'x'"))
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text("DELETE FROM ai_credit_entries"))


async def test_workspace_purge_may_delete_entries(ws: Workspace) -> None:
    """Workspace deletion (ADR 0068) deletes every tenant table's rows, the ledger's too."""
    await grant(ws, 5)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("SELECT set_config('app.tenant_purge', :t, true)"), {"t": str(ws.tenant_id)}
        )
        deleted = await s.execute(text("DELETE FROM ai_credit_entries"))
        assert deleted.rowcount == 1
