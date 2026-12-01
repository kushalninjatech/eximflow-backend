"""Alembic environment: async, runs as the owner role (POSTGRES_MIGRATE_DSN)."""

from __future__ import annotations

import asyncio
import re

from alembic import context
from pydantic import SecretStr
from sqlalchemy.engine import Connection

import app.models  # noqa: F401 - registers every model on Base.metadata
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import create_engine

target_metadata = Base.metadata

# Monthly/default partitions are created at runtime by maintenance functions (ADR 0006), never by
# models: autogenerate must not see them as tables to drop.
_PARTITION = re.compile(r"^[a-z_]+_(p\d{6}|default)$")


def include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    if not reflected or compare_to is not None:
        return True
    if type_ == "table":
        return not (name and _PARTITION.fullmatch(name))
    if type_ == "index":
        table = getattr(obj, "table", None)
        return not (table is not None and _PARTITION.fullmatch(table.name))
    return True


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_object=include_object,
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
