"""Migration 0912 (#127): the shadow job CHECKs gain `voice_note_reading`. The downgrade deletes
that job's runs and restores the CHECKs; upgrade → downgrade → upgrade on a database of its own."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.shadow import ShadowRun
from tests.integration.conftest import PrivateStack, Workspace, provision_workspace

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
REVISION = "0912"
JOB = "voice_note_reading"
TABLES = ("shadow_runs", "shadow_matches", "ai_job_metrics_daily")


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _check(engine: AsyncEngine, table: str) -> str:
    async with engine.connect() as conn:
        value: Any = await conn.scalar(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"),
            {"n": f"ck_{table}_job_valid"},
        )
    return str(value)


def _run(ws: Workspace, job: str) -> ShadowRun:
    subject = uuid.uuid4()
    return ShadowRun(
        tenant_id=ws.tenant_id,
        job=job,
        subject_type="voice_note",
        subject_id=subject,
        dedupe_key=f"{job}:{subject}",
        observe_until=datetime(2027, 1, 1, tzinfo=UTC),
    )


async def _jobs(ws: Workspace) -> list[str]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        rows = await s.execute(text("SELECT job FROM shadow_runs ORDER BY job"))
        return list(rows.scalars().all())


async def test_round_trip(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    ws = await provision_workspace(private_stack.api_sessions)

    for table in TABLES:
        assert f"'{JOB}'" in await _check(engine, table)
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        s.add_all([_run(ws, JOB), _run(ws, "document_reading")])
    with pytest.raises(DBAPIError):
        async with tenant_session(_ctx(ws), ws.sessions) as s:
            s.add(_run(ws, "voice_note_nope"))

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision(REVISION)
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)  # re-chained at each train: never a literal id
    try:
        await asyncio.to_thread(command.downgrade, cfg, REVISION)
        await asyncio.to_thread(command.downgrade, cfg, below)
        for table in TABLES:
            check = await _check(engine, table)
            assert JOB not in check
            assert "'document_reading'" in check
        assert await _jobs(ws) == ["document_reading"]
        async with engine.connect() as conn:
            forced = await conn.scalar(
                text("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'shadow_runs'")
            )
        assert forced is True
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        s.add(_run(ws, JOB))
    assert await _jobs(ws) == ["document_reading", JOB]
