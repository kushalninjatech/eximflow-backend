"""Async database engine + session factory + the tenant-scoped transaction.

Every unit of work runs inside `tenant_session(ctx)`: it begins a transaction and sets
`app.tenant_id` / `app.actor_id` with `set_config(..., is_local => true)`, so the settings vanish at
commit and pooled connections never leak a tenant (safe behind PgBouncer transaction pooling). RLS
policies read these settings (ADR 0006).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings
from app.core.tenancy import TenantContext
from app.db.after_commit import discard, run_after_commit
from app.db.entities import set_entity_scope

_SET_CONTEXT = text(
    "SELECT set_config('app.tenant_id', :tenant_id, true),"
    " set_config('app.actor_id', :actor_id, true),"
    " set_config('app.entity_id', :entity_id, true)"
)


def create_engine(settings: Settings, *, migrate: bool = False) -> AsyncEngine:
    dsn = (settings.postgres_migrate_dsn if migrate else settings.postgres_dsn).get_secret_value()
    connect_args: dict[str, Any] = {
        "server_settings": {
            "timezone": "UTC",
            # Migrations may legitimately run long (backfills, index builds): no timeout there.
            "statement_timeout": "0" if migrate else str(settings.db_statement_timeout_ms),
            "application_name": f"eximflow-{settings.cell_id}",
        }
    }
    if settings.db_transaction_pooler:
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0
    return create_async_engine(
        dsn,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_recycle=1800,
        connect_args=connect_args,
    )


# What services and workers receive to open their own transactions (they never import SQLAlchemy).
SessionMaker = async_sessionmaker[AsyncSession]
# The session a `tenant_session` yields, for services that assemble repositories on it.
type DbSession = AsyncSession

# Connections open lazily, so importing this module touches no database.
engine = create_engine(get_settings())
SessionFactory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@asynccontextmanager
async def tenant_session(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[AsyncSession]:
    """One transaction for one tenant. Commits on success, rolls back on error.

    `app.entity_id` is the entity new records default to; a restricted member's entities limit
    every ORM read and write of entity-scoped records (`app.db.entities`).

    After a successful commit it runs the session's after-commit callbacks (`app.db.after_commit`).
    """
    async with factory() as session:
        try:
            async with session.begin():
                await session.execute(
                    _SET_CONTEXT,
                    {
                        "tenant_id": str(ctx.tenant_id),
                        "actor_id": str(ctx.actor_id) if ctx.actor_id else "",
                        "entity_id": str(ctx.entity_id) if ctx.entity_id else "",
                    },
                )
                # Members limited to some legal entities (ADR 0130 §3).
                set_entity_scope(session.sync_session, ctx.entity_scope)
                yield session
        except BaseException:
            discard(session)
            raise
        await run_after_commit(session)


@asynccontextmanager
async def system_session(
    factory: async_sessionmaker[AsyncSession] = SessionFactory,
) -> AsyncIterator[AsyncSession]:
    """A transaction with no tenant: tenant tables return zero rows.

    For global reference data (countries, ports, currencies) only.
    """
    async with factory() as session, session.begin():
        yield session
