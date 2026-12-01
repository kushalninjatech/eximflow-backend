"""Row-level security on every platform-access table, with real rows: what workspace A writes
(roles, keys and their request log, subscriptions, deliveries and attempts) is invisible to
workspace B's transactions and can't be written into from them."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    API,
    bearer,
    create_key,
    create_role,
    new_shipment,
    ok,
)
from tests.integration.platform_access.test_webhooks import Receiver, dispatcher, hold, subscribe

TABLES = (
    "custom_roles",
    "api_keys",
    "api_key_requests",
    "webhook_subscriptions",
    "webhook_deliveries",
    "webhook_delivery_attempts",
)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _count(ws: Workspace, table: str) -> int:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def test_every_new_table_is_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await create_role(client, ws)
    key = await create_key(client, ws, ["shipments:read"])
    await ok(await client.get(f"{API}/shipments", headers=bearer(key["token"])))
    await subscribe(client, ws, ["shipment.track_changed"])
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    await dispatcher(ws, Receiver()).dispatch_tenant(ws.tenant_id)
    for table in TABLES:
        assert await _count(ws, table) >= 1, table
        assert await _count(other_ws, table) == 0, table


async def test_another_workspace_cannot_write_rows_into_ours(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    with pytest.raises(DBAPIError):
        async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO custom_roles (id, tenant_id, name, permissions, hidden_fields,"
                    " version) VALUES (:id, :tenant, 'Intruder', '{}', '[]', 1)"
                ),
                {"id": uuid.uuid4(), "tenant": ws.tenant_id},
            )
