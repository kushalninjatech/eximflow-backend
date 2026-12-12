"""Migration 0907 (#124): `webhook_events.source` accepts `owner_whatsapp` and `user_channels`
gains `last_inbound_at`. The downgrade deletes the `owner_whatsapp` replay rows, restores the
CHECK and drops the column; upgrade -> downgrade -> upgrade on a database of its own."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from tests.integration.conftest import PrivateStack

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
REVISION = "0907"
SOURCE_CHECK = "ck_webhook_events_source_valid"


async def _source_check(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        value: Any = await conn.scalar(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"),
            {"n": SOURCE_CHECK},
        )
    return str(value)


async def _has_column(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        found = await conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns"
                " WHERE table_name = 'user_channels' AND column_name = 'last_inbound_at'"
            )
        )
    return bool(found)


async def _event(engine: AsyncEngine, source: str, event_id: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO webhook_events (id, source, event_id, status, body_sha256,"
                " received_at, attempts) VALUES (gen_random_uuid(), :s, :e, 'processed',"
                " repeat('a', 64), :t, 1)"
            ),
            {"s": source, "e": event_id, "t": clock.now()},
        )


async def _sources(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT source FROM webhook_events WHERE event_id LIKE 'm0907-%'")
        )
        return sorted(r[0] for r in rows)


async def test_round_trip(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    assert "'owner_whatsapp'" in await _source_check(engine)
    assert "'composio'" in await _source_check(engine)
    assert await _has_column(engine)
    await _event(engine, "owner_whatsapp", "m0907-1")
    await _event(engine, "composio", "m0907-2")
    with pytest.raises(DBAPIError):
        await _event(engine, "owner_whatsapp_nope", "m0907-3")

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision(REVISION)
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)  # re-chained at each train: never a literal id
    try:
        await asyncio.to_thread(command.downgrade, cfg, REVISION)
        await asyncio.to_thread(command.downgrade, cfg, below)
        await engine.dispose()
        check = await _source_check(engine)
        assert "'owner_whatsapp'" not in check
        assert "'composio'" in check
        assert not await _has_column(engine)
        assert await _sources(engine) == ["composio"]
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        await engine.dispose()
    assert "'owner_whatsapp'" in await _source_check(engine)
    assert await _has_column(engine)
    await _event(engine, "owner_whatsapp", "m0907-4")
    assert await _sources(engine) == ["composio", "owner_whatsapp"]
