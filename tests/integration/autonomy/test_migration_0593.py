"""Migration 0593 (owner decision 2026-12-08, ADR 0210 §8.2): the workspace desk-case budget
defaults to USD 0.50. Untouched settings rows on the old default of 5 move to 0.50; a value a
person saved stays. The downgrade restores 5 for untouched rows and the old server default."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0593")
    .down_revision
)
UNTOUCHED = uuid.UUID("01890000-0000-7000-8000-000000000593")
SAVED = uuid.UUID("01890000-0000-7000-8000-000000001593")
FRESH = uuid.UUID("01890000-0000-7000-8000-000000002593")


async def _run(dsn: str, tenant: uuid.UUID, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, tenant: uuid.UUID, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, tenant, sql, **params))


def _insert(url: str, tenant: uuid.UUID, budget: str | None, updated_by: uuid.UUID | None) -> None:
    columns, values = "id, tenant_id, version, updated_by", ":id, :t, 1, :u"
    if budget is not None:
        columns += ", desk_case_budget_usd"
        values += f", {budget}"
    run(
        url,
        tenant,
        f"INSERT INTO ai_workspace_settings ({columns}) VALUES ({values})",
        id=uuid.uuid4(),
        t=tenant,
        u=updated_by,
    )


def _budget(url: str, tenant: uuid.UUID) -> Decimal:
    [(value,)] = run(url, tenant, "SELECT desk_case_budget_usd FROM ai_workspace_settings")
    return Decimal(value)


def test_0593_moves_untouched_defaults_to_half_a_dollar_and_back(empty_db: Config) -> None:
    cfg = empty_db
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(cfg, PARENT)
    _insert(url, UNTOUCHED, None, None)
    _insert(url, SAVED, "5", uuid.uuid4())
    assert _budget(url, UNTOUCHED) == Decimal("5")

    command.upgrade(cfg, "0593")
    assert _budget(url, UNTOUCHED) == Decimal("0.5")
    assert _budget(url, SAVED) == Decimal("5")
    _insert(url, FRESH, None, None)
    assert _budget(url, FRESH) == Decimal("0.5")

    command.downgrade(cfg, PARENT)
    assert _budget(url, UNTOUCHED) == Decimal("5")
    assert _budget(url, FRESH) == Decimal("5")
    assert _budget(url, SAVED) == Decimal("5")
