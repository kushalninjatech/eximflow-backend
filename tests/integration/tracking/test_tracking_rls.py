"""Tenant isolation for every table migration 0025 adds, the cross-tenant lookups returning tenant
ids only, model/migration parity, and the widened CHECK constraints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clients.tracking.base import VesselPosition
from app.core import clock
from app.core.tracking_constants import EventClassifier
from app.db.base import Base
from app.db.session import system_session, tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import system_ctx
from tests.integration.tracking.api_support import party, quote_body
from tests.integration.tracking.support import (
    activate,
    event,
    ingest,
    registry,
    seed_shipment,
    subscribe,
)

TABLES = (
    "tracking_subscriptions",
    "tracking_events",
    "vessel_positions",
    "shipment_exceptions",
    "freight_quotes",
    "freight_quote_lines",
)
T = datetime(2031, 3, 3, 8, tzinfo=UTC)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    """At least one row in every new table for `ws`."""
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id, f"ext-{uuid.uuid4().hex[:8]}")
    await ingest(
        ws,
        sub.id,
        [event("LOAD", T + timedelta(days=4), cls=EventClassifier.EST, vessel="OTHER", voyage="1")],
        at=T + timedelta(days=1),
        positions=(
            VesselPosition(
                vessel_name="OTHER",
                latitude=Decimal("1"),
                longitude=Decimal("2"),
                position_at=T,
            ),
        ),
    )
    forwarder = await party(client, ws, "Synthetic Forwarding GmbH", "freight_forwarder")
    r = await client.post(
        "/api/v1/freight-quotes", json=quote_body(forwarder), headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    return ws


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(system_ctx(filled), filled.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(system_ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert theirs == 0
    assert updated == []
    assert deleted == []


@pytest.mark.parametrize("table", TABLES)
async def test_rows_cannot_move_to_another_tenant(filled: Workspace, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(system_ctx(filled), filled.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :t"), {"t": uuid.uuid4()})


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_cannot_insert_for_another_tenant(filled: Workspace, other_ws: Workspace) -> None:
    (sid,) = await _one(filled, "SELECT shipment_id FROM tracking_subscriptions LIMIT 1")
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(system_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO tracking_subscriptions (id, tenant_id, shipment_id, provider,"
                    " ref_type, ref_value, status, poll_failures, last_free_days)"
                    " VALUES (:id, :t, :s, 'fake', 'booking', 'X', 'pending', 0, '{}')"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id, "s": sid},
            )


async def test_lookups_return_tenant_ids_only(filled: Workspace, other_ws: Workspace) -> None:
    (ext,) = await _one(filled, "SELECT external_id FROM tracking_subscriptions LIMIT 1")
    async with system_session(filled.sessions) as s:
        tenants = (
            (await s.execute(text("SELECT tenants_for_tracking_key('fake', :k)"), {"k": ext}))
            .scalars()
            .all()
        )
        assert tenants == [filled.tenant_id]
        none = (
            (await s.execute(text("SELECT tenants_for_tracking_key('terminal49', :k)"), {"k": ext}))
            .scalars()
            .all()
        )
        assert none == []
        # Direct reads of the table without a tenant still return nothing.
        assert (
            await s.execute(text("SELECT count(*) FROM tracking_subscriptions"))
        ).scalar_one() == 0
        due = (
            (
                await s.execute(
                    text("SELECT due_tracking_poll_tenants(:at, 1000)"),
                    {"at": clock.now() + timedelta(days=3650)},
                )
            )
            .scalars()
            .all()
        )
    assert other_ws.tenant_id not in due


async def test_check_constraints_accept_tracking_values(filled: Workspace) -> None:
    async with tenant_session(system_ctx(filled), filled.sessions) as s:
        sources = (await s.execute(text("SELECT DISTINCT source FROM tasks"))).scalars().all()
    assert "tracking" in sources


async def _one(ws: Workspace, sql: str) -> tuple[object, ...]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        row = (await s.execute(text(sql))).first()
    assert row is not None
    return tuple(row)


def _diff(conn: Connection) -> list[object]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    ours = {*TABLES, "shipments", "tasks", "webhook_events"}

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                name = getattr(part, "name", None) or getattr(
                    getattr(part, "table", None), "name", None
                )
                if name in ours or (isinstance(part, str) and part in ours):
                    return True
        return False

    return [d for d in compare_metadata(ctx, Base.metadata) if touches(d)]


async def test_models_match_the_migration(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
