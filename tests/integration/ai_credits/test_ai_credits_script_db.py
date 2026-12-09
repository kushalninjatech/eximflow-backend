"""`scripts/ai_credits.py` on the real database (#711, AC7): a new effective-dated rate, a
grant by slug with `ops_audit` actor "cli", and exit 2 for an unknown workspace."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_credits import SEED_EFFECTIVE_FROM, CreditEntryKind
from app.core.ai_usage import Meter
from app.db.session import system_session, tenant_session
from app.models.ai_credits import AICreditRate
from app.models.tenant import Tenant
from app.repositories.ai_credits import AICreditRepository
from scripts import ai_credits
from tests.integration.ai_credits.ops_support import ops_audits
from tests.integration.ai_credits.support import balance, entries, sys_ctx
from tests.integration.conftest import Workspace

D = Decimal


async def test_set_rate_inserts_row(
    api_sessions: async_sessionmaker[AsyncSession],
    owner_sessions: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = datetime(2027, 1, 1, tzinfo=UTC)
    after = datetime(2027, 3, 1, tzinfo=UTC)
    argv = ["set-rate", "--meter", "voice_minutes", "--credits-per-unit", "3.5"]
    code = await ai_credits.main(
        [*argv, "--from", "2027-02-01", "--note", "repriced"],
        sessions=api_sessions,
        migrate_sessions=owner_sessions,
    )
    assert code == 0, capsys.readouterr().err
    async with system_session(api_sessions) as s:
        repo = AICreditRepository(s)
        assert await repo.rate_at(Meter.VOICE_MINUTES, before) == D(1)  # past debits unchanged
        assert await repo.rate_at(Meter.VOICE_MINUTES, after) == D("3.5")
        rows = (
            (await s.execute(select(AICreditRate).where(AICreditRate.meter == "voice_minutes")))
            .scalars()
            .all()
        )
    assert {r.effective_from for r in rows} >= {
        SEED_EFFECTIVE_FROM,
        datetime(2027, 2, 1, tzinfo=UTC),
    }
    # The same meter and time again is refused (exit 1), nothing changes.
    again = await ai_credits.main(
        [*argv, "--from", "2027-02-01"], sessions=api_sessions, migrate_sessions=owner_sessions
    )
    assert again == 1
    # Tidy: the card is shared by every test in the session.
    async with owner_sessions() as s, s.begin():
        row = (
            await s.execute(
                select(AICreditRate).where(
                    AICreditRate.meter == "voice_minutes",
                    AICreditRate.effective_from == datetime(2027, 2, 1, tzinfo=UTC),
                )
            )
        ).scalar_one()
        await s.delete(row)


async def test_grant_by_slug(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    async with system_session(ws.sessions) as s:
        slug = (await s.execute(select(Tenant.slug).where(Tenant.id == ws.tenant_id))).scalar_one()
    argv = ["grant", "--workspace", slug, "--amount", "300", "--reason", "Launch goodwill"]
    code = await ai_credits.main([*argv, "--key", "once"], sessions=ws.sessions)
    assert code == 0, capsys.readouterr().err
    assert await ai_credits.main([*argv, "--key", "once"], sessions=ws.sessions) == 0
    assert await balance(ws) == D(300)  # the same key twice: one top-up
    [entry] = await entries(ws, CreditEntryKind.TOP_UP)
    assert (entry.actor_label, entry.reason) == ("cli", "Launch goodwill")
    [audit] = await ops_audits(ws)
    assert (audit.action, audit.actor_label, audit.actor_user_id) == (
        "credits.topped_up",
        "cli",
        None,
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        assert await AICreditRepository(s).account() is not None


async def test_unknown_workspace_exit_2(
    api_sessions: async_sessionmaker[AsyncSession], capsys: pytest.CaptureFixture[str]
) -> None:
    code = await ai_credits.main(
        ["grant", "--workspace", "no-such-workspace", "--amount", "5", "--reason", "x"],
        sessions=api_sessions,
    )
    assert code == 2
    assert "No such workspace" in capsys.readouterr().err
