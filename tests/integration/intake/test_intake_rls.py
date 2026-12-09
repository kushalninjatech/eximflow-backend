"""Migration 0023: tenant isolation of the three new tables, model parity, the widened risk-flag
constraints, and a downgrade/upgrade cycle that narrows the flags safely."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import tenant_session
from app.models.intake import Commitment, MessageAnalysis, RequirementAnalysis
from app.models.message import MessageThread
from app.models.orders import Requirement
from app.seed.reference import load_reference
from tests.integration.conftest import ROOT, Workspace
from tests.integration.downgrade_helpers import clear_downgrade_blockers

TABLES = ("message_analyses", "commitments", "requirement_analyses")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def seed(ws: Workspace) -> dict[str, uuid.UUID]:
    """One row in each new table (and the parents they need) for `ws`'s tenant."""
    tid = ws.tenant_id
    async with tenant_session(ctx(ws), ws.sessions) as s:
        thread = MessageThread(
            tenant_id=tid,
            channel="email",
            provider="gmail",
            external_thread_id=f"t-{uuid.uuid4().hex}",
            participants=[],
            link_status="needs_linking",
            risk_flags=["prompt_injection"],
            risk_details=[],
            candidate_refs=[],
            held=True,
            hold_reason="prompt_injection",
        )
        s.add(thread)
        await s.flush()
        message_id = uuid.uuid4()
        analysis = MessageAnalysis(
            tenant_id=tid,
            message_id=message_id,
            thread_id=thread.id,
            status="held",
            risk_flags=["prompt_injection", "suspected_phishing"],
        )
        commitment = Commitment(
            tenant_id=tid,
            thread_id=thread.id,
            message_id=message_id,
            promise="send the BL draft",
            due_at=NOW,
            check_at=NOW + timedelta(minutes=15),
            due_source="text",
        )
        requirement = Requirement(
            tenant_id=tid, ref=f"RFQ-{uuid.uuid4().hex[:6]}", status="new", received_at=NOW
        )
        s.add_all([analysis, commitment, requirement])
        await s.flush()
        req_analysis = RequirementAnalysis(
            tenant_id=tid, requirement_id=requirement.id, status="completed", analysed_at=NOW
        )
        s.add(req_analysis)
        await s.flush()
        return {
            "thread": thread.id,
            "message_analyses": analysis.id,
            "commitments": commitment.id,
            "requirement_analyses": req_analysis.id,
            "requirement": requirement.id,
        }


MODELS = {
    "message_analyses": MessageAnalysis,
    "commitments": Commitment,
    "requirement_analyses": RequirementAnalysis,
}


async def test_tenants_cannot_see_or_change_each_others_rows(
    ws: Workspace, other_ws: Workspace
) -> None:
    mine = await seed(ws)
    await seed(other_ws)
    for table, model in MODELS.items():
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            ids = set((await s.execute(select(model.id))).scalars())  # type: ignore[attr-defined]
            assert mine[table] not in ids, table
            assert len(ids) == 1, table
            changed = await s.execute(
                update(model).where(model.id == mine[table]).values(updated_at=func.now())  # type: ignore[attr-defined]
            )
            assert changed.rowcount == 0, table  # type: ignore[attr-defined]


async def insert_as(ws: Workspace, row: object) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(row)
        await s.flush()


@pytest.mark.parametrize("table", TABLES)
async def test_inserting_for_another_tenant_is_refused(
    table: str, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await seed(ws)
    rows: dict[str, object] = {
        "message_analyses": MessageAnalysis(
            tenant_id=ws.tenant_id,
            message_id=uuid.uuid4(),
            thread_id=mine["thread"],
            status="completed",
        ),
        "commitments": Commitment(
            tenant_id=ws.tenant_id,
            thread_id=mine["thread"],
            message_id=uuid.uuid4(),
            promise="x",
            due_at=NOW,
            check_at=NOW,
            due_source="text",
        ),
        "requirement_analyses": RequirementAnalysis(
            tenant_id=ws.tenant_id,
            requirement_id=mine["requirement"],
            status="completed",
            analysed_at=NOW,
        ),
    }
    with pytest.raises(DBAPIError):
        await insert_as(other_ws, rows[table])


async def test_no_tenant_context_sees_nothing(ws: Workspace, app_engine: AsyncEngine) -> None:
    await seed(ws)
    async with app_engine.connect() as conn:
        for table in TABLES:
            count = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            assert count == 0, table


async def test_unknown_risk_flags_are_refused(ws: Workspace) -> None:
    mine = await seed(ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                update(MessageThread)
                .where(MessageThread.id == mine["thread"])
                .values(risk_flags=["made_up_flag"])
            )


def _diff(conn: Connection) -> list[object]:
    mc = MigrationContext.configure(conn, opts={"compare_type": True})

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                name = getattr(part, "name", None) or getattr(
                    getattr(part, "table", None), "name", None
                )
                if name in TABLES:
                    return True
        return False

    return [d for d in compare_metadata(mc, Base.metadata) if touches(d)]


async def test_models_match_the_migration(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []


async def test_downgrade_narrows_flags_and_upgrade_restores(
    stack_settings: Settings, owner_engine: AsyncEngine, ws: Workspace
) -> None:
    mine = await seed(ws)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = stack_settings.postgres_migrate_dsn
    try:
        await clear_downgrade_blockers(owner_engine)
        await asyncio.to_thread(command.downgrade, cfg, "0015")
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
            )
            row = (
                await conn.execute(
                    text("SELECT risk_flags, hold_reason, held FROM message_threads WHERE id = :i"),
                    {"i": mine["thread"]},
                )
            ).one()
            tables = set(
                (
                    await conn.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                    )
                ).scalars()
            )
        assert row.risk_flags == []
        assert row.hold_reason is None
        assert row.held is True  # still held for a person
        assert not tables & set(TABLES)
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        async with AsyncSession(owner_engine) as s, s.begin():
            await load_reference(s)
    async with owner_engine.connect() as conn:
        tables = set(
            (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars()
        )
    assert set(TABLES) <= tables
