"""Migration 0015: tenant isolation for every new table, the global replay log, the
SECURITY DEFINER tenant lookup, message partitions, model parity and a downgrade cycle."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core import clock
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.ids import new_id
from app.core.integration_constants import WebhookEventStatus
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import system_session, tenant_session
from app.models.imports import Import, ImportRow
from app.models.integration import IntegrationConnection
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.repositories.integration import IntegrationConnectionRepository, WebhookEventRepository
from app.seed.reference import load_reference
from tests.integration.conftest import ROOT
from tests.integration.downgrade_helpers import clear_downgrade_blockers

NEW_TENANT_TABLES = (
    "integration_connections",
    "message_threads",
    "messages",
    "message_keys",
    "message_attachments",
    "imports",
    "import_rows",
)


def ctx(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)


async def seed(
    sessions: async_sessionmaker[AsyncSession], tenant_id: uuid.UUID
) -> dict[str, uuid.UUID]:
    """One row in every new tenant table for `tenant_id`."""
    now = clock.now()
    async with tenant_session(ctx(tenant_id), sessions) as s:
        conn = IntegrationConnection(
            tenant_id=tenant_id,
            provider="gmail",
            status="active",
            composio_account_id=f"ca_{uuid.uuid4().hex}",
        )
        thread = MessageThread(
            tenant_id=tenant_id, channel="email", provider="gmail", external_thread_id="t"
        )
        s.add_all([conn, thread])
        await s.flush()
        message = Message(
            id=new_id(),
            created_at=now,
            tenant_id=tenant_id,
            thread_id=thread.id,
            channel="email",
            provider="gmail",
            direction="inbound",
            provider_message_id="m",
        )
        key = MessageKey(
            tenant_id=tenant_id,
            provider="gmail",
            provider_message_id="m",
            message_id=message.id,
            message_created_at=now,
        )
        att = MessageAttachment(
            tenant_id=tenant_id, message_id=message.id, thread_id=thread.id, filename="a.pdf"
        )
        imp = Import(
            tenant_id=tenant_id,
            kind="parties",
            filename="p.csv",
            file_key="k",
            file_sha256="0" * 64,
            size_bytes=1,
            row_count=1,
        )
        s.add_all([message, key, att, imp])
        await s.flush()
        row = ImportRow(tenant_id=tenant_id, import_id=imp.id, row_number=2, cells=["x"])
        s.add(row)
        await s.flush()
        return {
            "integration_connections": conn.id,
            "message_threads": thread.id,
            "messages": message.id,
            "message_keys": key.id,
            "message_attachments": att.id,
            "imports": imp.id,
            "import_rows": row.id,
        }


@pytest.fixture
async def two_tenants(
    app_sessions: async_sessionmaker[AsyncSession],
) -> tuple[uuid.UUID, uuid.UUID, dict[str, uuid.UUID]]:
    a, b = uuid.uuid4(), uuid.uuid4()
    rows = await seed(app_sessions, a)
    await seed(app_sessions, b)
    return a, b, rows


@pytest.mark.parametrize("table", NEW_TENANT_TABLES)
async def test_tenant_sees_only_its_rows(
    app_sessions: async_sessionmaker[AsyncSession],
    two_tenants: tuple[uuid.UUID, uuid.UUID, dict[str, uuid.UUID]],
    table: str,
) -> None:
    a, b, rows_a = two_tenants
    async with tenant_session(ctx(a), app_sessions) as s:
        tenants = set((await s.execute(text(f"SELECT tenant_id FROM {table}"))).scalars())
    assert tenants == {a}
    async with tenant_session(ctx(b), app_sessions) as s:
        found = (
            await s.execute(
                text(f"SELECT count(*) FROM {table} WHERE id = :id"), {"id": rows_a[table]}
            )
        ).scalar_one()
        assert found == 0
        updated = await s.execute(
            text(f"UPDATE {table} SET tenant_id = tenant_id WHERE id = :id"), {"id": rows_a[table]}
        )
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        deleted = await s.execute(
            text(f"DELETE FROM {table} WHERE id = :id"), {"id": rows_a[table]}
        )
        assert deleted.rowcount == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize("table", NEW_TENANT_TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    app_engine: AsyncEngine, two_tenants: object, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def _add(
    sessions: async_sessionmaker[AsyncSession], as_tenant: uuid.UUID, row: object
) -> None:
    async with tenant_session(ctx(as_tenant), sessions) as s:
        s.add(row)
        await s.flush()


async def test_cannot_write_rows_for_another_tenant(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    thread = MessageThread(tenant_id=b, channel="email", provider="gmail")
    with pytest.raises(DBAPIError):
        await _add(app_sessions, a, thread)
    message = Message(
        id=new_id(),
        created_at=clock.now(),
        tenant_id=b,
        thread_id=uuid.uuid4(),
        channel="email",
        provider="gmail",
        direction="inbound",
        provider_message_id="x",
    )
    with pytest.raises(DBAPIError):
        await _add(app_sessions, a, message)


async def test_message_partitions_exist_and_are_forced_rls(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_inherits i "
                    "JOIN pg_class c ON c.oid = i.inhrelid JOIN pg_class p ON p.oid = i.inhparent "
                    "WHERE p.relname = 'messages'"
                )
            )
        ).all()
    names = {r[0] for r in rows}
    assert {"messages_default", "messages_p202611", "messages_p202801"} <= names
    assert all(r[1] and r[2] for r in rows)


async def test_ensure_message_partitions_is_idempotent_for_the_app(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        created = (
            await conn.execute(text("SELECT ensure_message_partitions(DATE '2028-02-01', 2)"))
        ).scalar_one()
        again = (
            await conn.execute(text("SELECT ensure_message_partitions(DATE '2028-02-01', 2)"))
        ).scalar_one()
    assert (created, again) == (2, 0)
    with pytest.raises(DBAPIError):
        async with app_engine.begin() as conn:
            await conn.execute(text("SELECT ensure_message_partitions(DATE '2028-02-01', 99)"))


async def test_message_rows_land_in_their_month(
    app_sessions: async_sessionmaker[AsyncSession], owner_engine: AsyncEngine
) -> None:
    tenant = uuid.uuid4()
    async with tenant_session(ctx(tenant), app_sessions) as s:
        thread = MessageThread(tenant_id=tenant, channel="email", provider="gmail")
        s.add(thread)
        await s.flush()
        s.add(
            Message(
                id=new_id(),
                created_at=datetime(2027, 3, 5, tzinfo=UTC),
                tenant_id=tenant,
                thread_id=thread.id,
                channel="email",
                provider="gmail",
                direction="inbound",
                provider_message_id="p",
            )
        )
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant)}
        )
        part = (
            await conn.execute(
                text("SELECT tableoid::regclass::text FROM messages WHERE tenant_id = :t"),
                {"t": tenant},
            )
        ).scalar_one()
    assert part == "messages_p202703"


async def test_tenant_lookup_returns_only_a_tenant_id(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    tenant = uuid.uuid4()
    account = f"ca_{uuid.uuid4().hex}"
    async with tenant_session(ctx(tenant), app_sessions) as s:
        s.add(
            IntegrationConnection(
                tenant_id=tenant, provider="gmail", status="active", composio_account_id=account
            )
        )
    async with system_session(app_sessions) as s:
        repo = IntegrationConnectionRepository(s)
        assert await repo.tenant_for_account(account) == tenant
        assert await repo.tenant_for_account("ca_unknown") is None
        # Without a tenant the table itself stays invisible.
        assert (
            await s.execute(select(func.count()).select_from(IntegrationConnection))
        ).scalar_one() == 0


async def test_composio_account_is_unique_across_tenants(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    account = f"ca_{uuid.uuid4().hex}"
    t1 = uuid.uuid4()
    async with tenant_session(ctx(t1), app_sessions) as s:
        s.add(IntegrationConnection(tenant_id=t1, provider="gmail", composio_account_id=account))
    t2 = uuid.uuid4()
    duplicate = IntegrationConnection(tenant_id=t2, provider="gmail", composio_account_id=account)
    with pytest.raises(DBAPIError):
        await _add(app_sessions, t2, duplicate)


async def test_webhook_events_are_global_and_claimed_once(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    event_id = f"msg_{uuid.uuid4().hex}"
    now = clock.now()
    async with system_session(app_sessions) as s:
        first, new = await WebhookEventRepository(s).claim(
            source="composio", event_id=event_id, event_type=None, body_sha256="a" * 64, now=now
        )
        assert new is True
    async with system_session(app_sessions) as s:
        again, new = await WebhookEventRepository(s).claim(
            source="composio", event_id=event_id, event_type=None, body_sha256="a" * 64, now=now
        )
        assert new is False
        assert again.id == first.id
        assert again.attempts == 2
        # Same id from another source is a different event.
        _, other = await WebhookEventRepository(s).claim(
            source="clerk", event_id=event_id, event_type=None, body_sha256="a" * 64, now=now
        )
        assert other is True


async def test_concurrent_deliveries_of_one_event_serialise(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    event_id = f"msg_{uuid.uuid4().hex}"

    async def deliver() -> bool:
        async with system_session(app_sessions) as s:
            repo = WebhookEventRepository(s)
            event, _ = await repo.claim(
                source="composio",
                event_id=event_id,
                event_type=None,
                body_sha256="b" * 64,
                now=clock.now(),
            )
            if event.status == "received":
                await repo.finish(event, WebhookEventStatus.ENQUEUED, now=clock.now(), error=None)
                return True
            return False

    results = await asyncio.gather(deliver(), deliver())
    assert sorted(results) == [False, True]


async def test_webhook_events_table_is_not_deletable_by_the_app(app_engine: AsyncEngine) -> None:
    with pytest.raises(DBAPIError):
        async with app_engine.begin() as conn:
            await conn.execute(text("DELETE FROM webhook_events"))


def _diff(conn: Connection) -> list[object]:
    ctx_ = MigrationContext.configure(conn, opts={"compare_type": True})
    ours = {*NEW_TENANT_TABLES, "webhook_events"}

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                name = getattr(part, "name", None) or getattr(
                    getattr(part, "table", None), "name", None
                )
                if name in ours:
                    return True
        return False

    return [d for d in compare_metadata(ctx_, Base.metadata) if touches(d)]


async def test_models_match_the_migration(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        diffs = await conn.run_sync(_diff)
    assert diffs == []


async def test_downgrade_and_upgrade_cycle(
    stack_settings: Settings, owner_engine: AsyncEngine
) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = stack_settings.postgres_migrate_dsn
    try:
        await clear_downgrade_blockers(owner_engine)
        await asyncio.to_thread(command.downgrade, cfg, "0004")
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        async with AsyncSession(owner_engine) as s, s.begin():
            await load_reference(s)
