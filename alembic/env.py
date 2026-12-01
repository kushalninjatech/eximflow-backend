"""Alembic environment: async, runs as the owner role (POSTGRES_MIGRATE_DSN)."""

from __future__ import annotations

import asyncio

from alembic import context
from pydantic import SecretStr
from sqlalchemy.engine import Connection

import app.models  # noqa: F401 - registers every model on Base.metadata
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import create_engine

target_metadata = Base.metadata


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    settings = get_settings()
    # Tests pass the DSN of their container through the Alembic config.
    override = context.config.attributes.get("dsn")
    if isinstance(override, SecretStr):
        settings = settings.model_copy(update={"postgres_migrate_dsn": override})
    engine = create_engine(settings, migrate=True)
    async with engine.connect() as conn:
        await conn.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported; run against a database")

asyncio.run(_run_async())
