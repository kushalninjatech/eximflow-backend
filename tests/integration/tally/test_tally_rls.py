"""Row-level security for every table migration 0060 adds (ADR 0006), and the one cross-tenant
read: the key lookup returns a tenant id only, for usable keys. All data is synthetic."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.payments.support import customer
from tests.integration.tally.support import (
    created,
    ctx,
    execute,
    lease,
    new_key,
    reconcile,
    register,
    report,
    set_mapping,
)

TABLES = (
    "tally_bridges",
    "tally_bridge_keys",
    "tally_settings",
    "tally_masters",
    "tally_party_ledgers",
    "tally_jobs",
    "tally_sync_items",
)


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> tuple[Workspace, str]:
    await set_mapping(client, ws)
    created_key = await new_key(client, ws)
    token = str(created_key["token"])
    await register(client, token)
    [job] = (await lease(client, token))["jobs"]
    [export] = job["items"]
    masters = {
        "ledger": [{"name": "Export Sales", "parent": "Sales Accounts"}],
        "group": [],
        "voucher_type": [],
        "stock_item": [],
    }
    await report(
        client, token, job["id"], [{"id": export["id"], "outcome": "exported", "masters": masters}]
    )
    await customer(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    await report(client, token, job["id"], [created(i["id"]) for i in job["items"]])
    return ws, token


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: tuple[Workspace, str], other_ws: Workspace, table: str
) -> None:
    ws, _ = filled
    async with tenant_session(ctx(ws), ws.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(
    filled: tuple[Workspace, str], table: str
) -> None:
    ws, _ = filled
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(
    filled: tuple[Workspace, str], other_ws: Workspace
) -> None:
    ws, _ = filled
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO tally_masters (id, tenant_id, kind, name, synced_at)"
                    " VALUES (:id, :t, 'ledger', 'Smuggled', now())"
                ),
                {"id": uuid.uuid4(), "t": ws.tenant_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: tuple[Workspace, str], app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_key_lookup_returns_the_tenant_of_usable_keys_only(
    filled: tuple[Workspace, str], app_engine: AsyncEngine
) -> None:
    ws, token = filled
    key_id = token.split(".", 1)[0].removeprefix("eftb_")

    async def lookup(value: str) -> object:
        async with app_engine.connect() as conn:
            return (
                await conn.execute(text("SELECT tenant_for_tally_bridge_key(:k)"), {"k": value})
            ).scalar_one()

    assert await lookup(key_id) == ws.tenant_id
    assert await lookup("aaaaaaaaaaaaaaaa") is None
    await execute(
        ws,
        "UPDATE tally_bridge_keys SET expires_at = now() - interval '1 second' WHERE key_id = :k",
        k=key_id,
    )
    assert await lookup(key_id) is None
    await execute(
        ws,
        "UPDATE tally_bridge_keys SET expires_at = NULL, status = 'revoked', revoked_at = now()"
        " WHERE key_id = :k",
        k=key_id,
    )
    assert await lookup(key_id) is None


async def test_key_ids_are_unique_across_workspaces(
    filled: tuple[Workspace, str], other_ws: Workspace
) -> None:
    _, token = filled
    key_id = token.split(".", 1)[0].removeprefix("eftb_")
    with pytest.raises(DBAPIError, match="uq_tally_bridge_keys_key_id"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO tally_bridge_keys (id, tenant_id, key_id, secret_hash, label,"
                    " status) VALUES (:id, :t, :k, :h, 'dup', 'active')"
                ),
                {"id": uuid.uuid4(), "t": other_ws.tenant_id, "k": key_id, "h": "0" * 64},
            )
